#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes data/countries.json, the country facts the assistant knows without internet.

  pip install pyreadr geonamescache xlrd && python3 tools/make-countries.py

* names, regions and population: UN World Population Prospects (its estimate for YEAR), from the
  UN Population Division's own data package (CC BY 3.0 IGO)
* size: UN Demographic Yearbook 2023, table 3 (GeoNames for the few places without one there)
* official languages of the 193 UN members and 2 observers: UNGEGN List of Country Names, April 2025
* how many people speak them, other languages and those of territories: Unicode CLDR (Unicode licence)
* capitals, neighbours, currency: GeoNames (CC BY 4.0)"""

import csv
import io
import json
import os
import re
import tempfile
import unicodedata
import urllib.request

import geonamescache
import pyreadr
import xlrd

YEAR = 2026
WPP = "https://raw.githubusercontent.com/PPgp/wpp2024/main/data/"
CLDR = "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/"
YEARBOOK = ("https://unstats.un.org/unsd/demographic-social/products/dyb/documents/dyb2023/"
            "table03.xls")
# Copied from https://unstats.un.org/unsd/ungegn/sessions/4th_session_2025/documents/GEGN.2_2025_171_CRP171_item5e.pdf
# ("National Official" of each country; languages without a code there have CLDR's here).
OFFICIAL = """
AD ca; AE ar; AF ps prs; AG en; AL sq; AM hy; AO pt; AR es; AT de; AU en; AZ az; BA bs hr sr; BB
en; BD bn; BE de fr nl; BF fr; BG bg; BH ar; BI fr rn; BJ fr; BN en ms; BO es ay qu; BR pt; BS en;
BT dz; BW en; BY be ru; BZ en; CA en fr; CD fr; CF fr sg; CG fr; CH de fr it rm; CI fr; CL es; CM
en fr; CN zh; CO es; CR es; CU es; CV pt; CY el tr; CZ cs; DE de; DJ ar fr; DK da; DM en; DO es;
DZ ar; EC es; EE et; EG ar; ER ar en ti; ES es; ET am; FI fi sv; FJ en fj; FM en; FR fr; GA fr; GB
en; GD en; GE ka; GH en; GM en; GN fr; GQ es fr; GR el; GT es; GW pt; GY en; HN es; HR hr; HT fr
ht; HU hu; ID id; IE en ga; IL ar he; IN en hi; IQ ar ku; IR fa; IS is; IT it; JM en; JO ar; JP
ja; KE en sw; KG ky ru; KH km; KI en gil; KM ar fr zdj; KN en; KP ko; KR ko; KW ar; KZ kk ru; LA
lo; LB ar; LC en; LI de; LK si ta; LR en; LS en st; LT lt; LU de fr lb; LV lv; LY ar; MA ar; MC
fr; MD ro; ME cnr; MG fr mg; MH en mh; MK mk; ML fr; MM my; MN mn; MR ar; MT en mt; MU en; MV dv;
MW en ny; MX es; MY ms; MZ pt; NA en; NE fr; NG en; NI es; NL nl; NO nb nn; NP ne; NR en na; NZ en
mi; OM ar; PA es; PE ay es qu; PG en ho tpi; PH en tl; PK en ur; PL pl; PS ar; PT pt; PW en pau;
PY es gn; QA ar; RO ro; RS sr; RU ru; RW en fr rw; SA ar; SB en; SC en fr crs; SD ar en; SE sv; SG
en ms ta zh; SI sl; SK sk; SL en; SM it; SN fr; SO ar so; SR nl; SS en; ST pt; SV es; SY ar; SZ en
ss; TD ar fr; TG fr; TH th; TJ tg; TL pt tet; TM tk; TN ar; TO en to; TR tr; TT en; TV en tvl; TZ
en sw; UA uk; UG en; US en; UY es; UZ uz; VA it la; VC en; VE es; VN vi; VU bi en fr; WS en sm; YE
ar; ZA af en nr st ss tn ts ve xh zu nso; ZM en; ZW en
"""
OFFICIAL = {x.split()[0]: x.split()[1:] for x in OFFICIAL.split(";")}
CLDR_CODE = {"tl": "fil", "prs": "fa"}            # the same language under another code
LANGUAGE = {"prs": "Dari (Persian)", "cnr": "Montenegrin", "zdj": "Comorian", "nb": "Norwegian (Bokmål)",
            "nn": "Norwegian (Nynorsk)"}
# the yearbook's names that differ from the population data's
YEARBOOK_NAME = {"Republic of South Sudan": "SS", "Democratic People's Republic of Korea": "KP",
                 "Holy See": "VA", "Netherlands (Kingdom of the)": "NL",
                 "United Kingdom of Great Britain and Northern Ireland": "GB",
                 "Micronesia (Federated States of)": "FM", "Saint Helena ex. dep.": "SH",
                 "Saint Helena: Ascension": "SH", "Saint Helena: Tristan da Cunha": "SH"}
OUT = os.path.join(os.path.dirname(__file__), "..", "data", "countries.json")
# Places in the UN's population data that aren't one of its 193 members.
NOT_MEMBERS = set("""AI AS AW AX BL BM BQ CK CW EH FK FO GF GG GI GL GP GU HK IM JE KY MF MO MP MQ
MS NC NU PF PM PR PS RE SH SX TC TK TW VA VG VI WF XK YT""".split())
UN_NAME = {"PS", "NL", "TL"}       # GeoNames' everyday name isn't one here
OBSERVERS = {"VA", "PS"}


def get(url):
    with urllib.request.urlopen(url, timeout=120) as r:
        return r.read()


def population():
    """{UN country number: people}."""
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "pop.rda")
        with open(path, "wb") as f:
            f.write(get(WPP + "popproj1dt.rda"))
        rows = pyreadr.read_r(path)["popproj1dt"]
    rows = rows[rows.year == YEAR]
    return {int(c): round((m + f) * 1000) for c, m, f in zip(rows.country_code, rows.popM, rows.popF)}


def plain(s):
    s = unicodedata.normalize("NFKD", s.lower())
    return " ".join(re.findall(r"[a-z]+", "".join(c for c in s if not unicodedata.combining(c))))


def sizes(codes):
    """{country: km²} from the yearbook; codes: {plain name: country}."""
    codes = codes | {plain(k): v for k, v in YEARBOOK_NAME.items()}
    sheet = xlrd.open_workbook(file_contents=get(YEARBOOK)).sheet_by_name("Data")
    assert "Superficie (km²)" in sheet.cell_value(3, 14)
    out, now = {}, None
    for r in range(6, sheet.nrows):
        row = sheet.row_values(r)
        if str(row[0]).strip() and not any(row[1:]):      # "Denmark - Danemark130", its numbers below
            now = codes.get(plain(re.split(r"\s+-\s+", str(row[0]))[0]))
        elif now and isinstance(row[14], float):
            out[now] = out.get(now, 0) + row[14]
    return {k: round(v) if v >= 10 or v == round(v) else round(v, 2) for k, v in out.items()}


def languages(iso, info, names):
    """The official ones, and those at least 1 in 20 people speak, most spoken first. For the
    countries on the UN's list, only what it says counts as official there."""
    listed = OFFICIAL.get(iso)
    if listed:
        info = info.get("languagePopulation", {})
        shares = {}
        for code, d in info.items():
            code = code.split("_")[0]
            shares[code] = max(shares.get(code, 0), float(d["_populationPercent"]))
        out = []
        for code in listed:
            own = CLDR_CODE.get(code, code)
            out.append({"name": LANGUAGE.get(code) or names[own], "percent": shares.pop(own, None),
                        "official": True, "regional": False})
        for code, share in shares.items():
            # ("no" is Norwegian without saying which of the two)
            if share >= 5 and code in names and not (iso == "NO" and code == "no"):
                out.append({"name": names[code], "percent": share, "official": False,
                            "regional": info.get(code, {}).get("_officialStatus") == "official_regional"})
        return sorted(out, key=lambda x: (not x["official"], -(x["percent"] or 0)))
    best = {}
    for code, d in info.get("languagePopulation", {}).items():
        share, status = float(d["_populationPercent"]), d.get("_officialStatus", "")
        name = names.get(code.split("_")[0])       # (the same language in two scripts is one)
        if not name or not (status in ("official", "de_facto_official") or share >= 5):
            continue
        if name not in best or share > best[name]["percent"]:
            best[name] = {"name": name, "percent": share,
                          "official": status in ("official", "de_facto_official"),
                          "regional": status == "official_regional"}
    return sorted(best.values(), key=lambda x: (not x["official"], -x["percent"]))


def main():
    # the Holy See isn't in the projections: its last count, from the Demographic Yearbook 2023
    counted = {336: (466, 2009)}
    people = population() | {k: n for k, (n, _) in counted.items()}
    places = list(csv.DictReader(io.StringIO(get(WPP + "UNlocations.txt").decode()), delimiter="\t"))
    info = json.loads(get(CLDR + "cldr-core/supplemental/territoryInfo.json"))
    info = info["supplemental"]["territoryInfo"]
    names = json.loads(get(CLDR + "cldr-localenames-full/main/en/languages.json"))
    names = names["main"]["en"]["localeDisplayNames"]["languages"]
    geo = geonamescache.GeonamesCache().get_countries()
    by_number = {v["isonumeric"]: k for k, v in geo.items()}
    by_number[412] = "XK"

    codes = {}
    for r in places:
        if iso := by_number.get(int(r["country_code"])):
            codes |= {plain(r["name"]): iso, plain(geo[iso]["name"]): iso}
    km2 = sizes(codes)
    missing = []

    countries = []
    for r in places:
        number = int(r["country_code"])
        if r["location_type"] != "4" or number not in people:
            continue
        iso = by_number[number]
        g = geo[iso]
        if iso not in km2:
            missing.append(iso)
        countries.append({
            "name": r["name"], "short": r["name"] if iso in UN_NAME else g["name"].strip(), "code": iso, "code3": g["iso3"],
            "un": "member" if iso not in NOT_MEMBERS else
                  "observer" if iso in OBSERVERS else "",
            "region": r["reg_name"], "continent": r["area_name"], "capital": g["capital"],
            "population": people[number],
            "population_year": counted[number][1] if number in counted else YEAR,
            "area_km2": km2.get(iso) or g["areakm2"],
            "size_from": "UN" if iso in km2 else "GeoNames",
            "currency": g["currencyname"], "languages": languages(iso, info.get(iso, {}), names),
            "neighbours": [n for n in g["neighbours"].split(",")
                           if n and {n, iso} != {"US", "CU"}]})        # (GeoNames counts Guantanamo)
    members = [c for c in countries if c["un"] == "member"]
    assert len(members) == 193, len(members)
    assert set(OFFICIAL) == {c["code"] for c in countries if c["un"]}
    assert set(missing) & set(OFFICIAL) <= {"SD"}, missing      # (Sudan's size is "..." there)
    assert all(c["languages"] and c["area_km2"] and c["population"] for c in members), [
        c["name"] for c in members if not (c["languages"] and c["area_km2"])]
    world = {r["name"]: people[int(r["country_code"])] for r in places
             if r["location_type"] in ("0", "2") and int(r["country_code"]) in people}
    data = {"year": YEAR, "sources": {
        "population": "United Nations, World Population Prospects 2024 (CC BY 3.0 IGO)",
        "size": "United Nations, Demographic Yearbook 2023",
        "official_languages": "United Nations Group of Experts on Geographical Names, 2025",
        "language_shares": "Unicode CLDR",
        "capital_currency_neighbours": "GeoNames (CC BY 4.0)"},
        "world": world, "countries": sorted(countries, key=lambda c: c["short"])}
    with open(OUT, "w", encoding="utf-8") as f:
        # one country per line, so changes are easy to read
        rows = ",\n".join(json.dumps(c, ensure_ascii=False) for c in data.pop("countries"))
        f.write(json.dumps(data, ensure_ascii=False)[:-1] + ', "countries": [\n' + rows + "\n]}\n")
    print(len(countries), "countries and territories,", len(members), "UN members; size from GeoNames:",
          ", ".join(missing))


if __name__ == "__main__":
    main()
