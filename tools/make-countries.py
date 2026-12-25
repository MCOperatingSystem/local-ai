#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Makes data/countries.json, the country facts the assistant knows without internet.

  pip install pyreadr geonamescache && python3 tools/make-countries.py

* names, regions and population: UN World Population Prospects (its estimate for YEAR), from the
  UN Population Division's own data package (CC BY 3.0 IGO)
* languages: Unicode CLDR (Unicode licence)
* land and water area, capitals, neighbours, currency: GeoNames (CC BY 4.0)"""

import csv
import io
import json
import os
import tempfile
import urllib.request

import geonamescache
import pyreadr

YEAR = 2026
WPP = "https://raw.githubusercontent.com/PPgp/wpp2024/main/data/"
CLDR = "https://raw.githubusercontent.com/unicode-org/cldr-json/main/cldr-json/"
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


def languages(info, names):
    """The official ones, and those at least 1 in 20 people speak, most spoken first."""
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
    people = population()
    places = list(csv.DictReader(io.StringIO(get(WPP + "UNlocations.txt").decode()), delimiter="\t"))
    info = json.loads(get(CLDR + "cldr-core/supplemental/territoryInfo.json"))
    info = info["supplemental"]["territoryInfo"]
    names = json.loads(get(CLDR + "cldr-localenames-full/main/en/languages.json"))
    names = names["main"]["en"]["localeDisplayNames"]["languages"]
    geo = geonamescache.GeonamesCache().get_countries()
    by_number = {v["isonumeric"]: k for k, v in geo.items()}
    by_number[412] = "XK"

    countries = []
    for r in places:
        number = int(r["country_code"])
        if r["location_type"] != "4" or number not in people:
            continue
        iso = by_number[number]
        g = geo[iso]
        countries.append({
            "name": r["name"], "short": r["name"] if iso in UN_NAME else g["name"].strip(), "code": iso, "code3": g["iso3"],
            "un": "member" if iso not in NOT_MEMBERS else
                  "observer" if iso in OBSERVERS else "",
            "region": r["reg_name"], "continent": r["area_name"], "capital": g["capital"],
            "population": people[number], "area_km2": g["areakm2"],
            "currency": g["currencyname"], "languages": languages(info.get(iso, {}), names),
            "neighbours": [n for n in g["neighbours"].split(",")
                           if n and {n, iso} != {"US", "CU"}]})        # (GeoNames counts Guantanamo)
    members = [c for c in countries if c["un"] == "member"]
    assert len(members) == 193, len(members)
    assert all(c["languages"] and c["area_km2"] and c["population"] for c in members), [
        c["name"] for c in members if not (c["languages"] and c["area_km2"])]
    world = {r["name"]: people[int(r["country_code"])] for r in places
             if r["location_type"] in ("0", "2") and int(r["country_code"]) in people}
    data = {"year": YEAR, "sources": {
        "population": "United Nations, World Population Prospects 2024 (CC BY 3.0 IGO)",
        "languages": "Unicode CLDR", "area_capital_currency_neighbours": "GeoNames (CC BY 4.0)"},
        "world": world, "countries": sorted(countries, key=lambda c: c["short"])}
    with open(OUT, "w", encoding="utf-8") as f:
        # one country per line, so changes are easy to read
        rows = ",\n".join(json.dumps(c, ensure_ascii=False) for c in data.pop("countries"))
        f.write(json.dumps(data, ensure_ascii=False)[:-1] + ', "countries": [\n' + rows + "\n]}\n")
    print(len(countries), "countries and territories,", len(members), "UN members")


if __name__ == "__main__":
    main()
