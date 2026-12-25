// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai.core

import java.net.URI
import java.net.URLDecoder
import java.text.Normalizer
import java.util.Locale

/** What the AI can look up without the internet, like knowledge.py on the computers: facts about every
 *  country (they come with the app) and the home PC's offline copy of Wikipedia. wikipedia.org itself is
 *  never loaded, because AI traffic is a burden for it. */
object Knowledge {
    private val data: Map<String, Any?> by lazy { Json.obj(Knowledge::class.java.getResource("/countries.json")!!.readText()) }
    private val all by lazy { data["countries"].asList().map { it.asMap() } }
    private val year get() = data["year"].asLong()

    private fun arg(type: String, about: String) = mapOf("type" to type, "description" to about)

    val COUNTRIES = Web.tool("country_facts", "Population, size, languages, capital, currency and neighbours of every country, from UN data " +
        "(no internet needed). Name countries, or leave that out to get a list, e.g. where a language is spoken or the biggest countries.", null,
        mapOf("countries" to arg("string", "One or more countries, with commas between them"),
            "language" to arg("string", "Only countries where this is spoken, e.g. Portuguese"),
            "region" to arg("string", "Only this part of the world, e.g. Europe or Western Africa"),
            "sort" to arg("string", "population, size or density"),
            "smallest" to arg("boolean", "Smallest first"), "limit" to arg("integer", "How many, normally 15")))
    val WIKIPEDIA = Web.tool("wikipedia", "Read English Wikipedia from an offline copy at the person's home. Use it first for general knowledge: " +
        "people, places, history, science, how things work. Returns the article that fits best and the names of others. It doesn't have " +
        "the latest news.", "query", mapOf("query" to arg("string", "An article's title or a few English words"),
            "page" to arg("integer", "Part of a long article, from 1")))

    const val NOT_ONLINE = "Pages on wikipedia.org aren't loaded, because AI traffic is a burden for Wikipedia. Nothing was opened. "

    fun isWikipedia(url: String): Boolean {
        val host = try { URI(url.substringBefore('?').substringBefore('#')).host } catch (e: Exception) { null } ?: url.substringAfter("://", "").takeWhile { it !in "/?#:" }
        return host.trimEnd('.').lowercase().let { it == "wikipedia.org" || it.endsWith(".wikipedia.org") }
    }

    /** The article a wikipedia.org address is about, or "". */
    fun titleOf(url: String): String = (Regex("[?&](?:title|search)=([^&#]+)").find(url) ?: Regex("//[^/]+/wiki/([^?#]+)").find(url))
        ?.let { try { URLDecoder.decode(it.groupValues[1].let { t -> if ("/wiki/" in it.value) t.replace("+", "%2B") else t }, "UTF-8") } catch (e: IllegalArgumentException) { "" } }
        .orEmpty().replace('_', ' ').trim()

    private val ALSO = mapOf("usa" to "US", "us" to "US", "america" to "US", "uk" to "GB", "britain" to "GB", "great britain" to "GB",
        "england" to "GB", "scotland" to "GB", "wales" to "GB", "holland" to "NL", "czechia" to "CZ", "czech republic" to "CZ",
        "ivory coast" to "CI", "burma" to "MM", "swaziland" to "SZ", "eswatini" to "SZ", "cape verde" to "CV", "cabo verde" to "CV",
        "macedonia" to "MK", "east timor" to "TL", "palestine" to "PS", "vatican" to "VA", "vatican city" to "VA", "holy see" to "VA",
        "uae" to "AE", "turkey" to "TR", "drc" to "CD", "dr congo" to "CD", "congo kinshasa" to "CD", "congo brazzaville" to "CG",
        "gambia" to "GM", "bahamas" to "BS", "congo" to "CD CG", "korea" to "KR KP")

    private fun plain(s: String) = Regex("[\\p{L}\\p{N}_]+").findAll(Normalizer.normalize(s.lowercase(Locale.ROOT), Normalizer.Form.NFKD)
        .replace(Regex("\\p{Mn}+"), "")).joinToString(" ") { it.value }

    private fun Map<String, Any?>.s(k: String) = this[k].asStr()
    private fun people(c: Map<String, Any?>) = c["population"].asLong()
    private fun size(c: Map<String, Any?>) = c["area_km2"].asDouble()
    private fun density(c: Map<String, Any?>) = people(c) / size(c)
    private fun n(v: Number) = if (v is Double && v % 1.0 != 0.0) v.toString() else String.format(Locale.ROOT, "%,d", v.toLong())
    private fun miles(km2: Double) = (km2 / 2.58998811).let { if (it < 10) String.format(Locale.ROOT, "%.2f", it) else n(Math.rint(it)) }
    private fun one(v: Double) = String.format(Locale.ROOT, "%,.1f", v)

    /** The country with this name; both for Korea and Congo. */
    private fun find(name: String): List<Map<String, Any?>> {
        val want = plain(name).removePrefix("the ").removePrefix("republic of ")
        val names = all.map { it to setOf(plain(it.s("short")).removePrefix("the "), plain(it.s("name")), it.s("code").lowercase(), it.s("code3").lowercase()) }
        val codes = ALSO[want].orEmpty().split(" ")
        return names.filter { it.first.s("code") in codes }.ifEmpty { names.filter { want in it.second } }
            .ifEmpty { if (want.length > 3) names.filter { x -> x.second.any { want in it } }.takeIf { it.size == 1 }.orEmpty() else emptyList() }
            .map { it.first }
    }

    private fun speaks(langs: List<Map<String, Any?>>) = langs.joinToString("; ") {
        val p = it["percent"].asDouble(-1.0)  // (not known for a few)
        val note = if (it["official"].asBool()) "official" else if (it["regional"].asBool()) "official in some regions" else ""
        val share = if (p < 0) "" else if (p < 1) "less than 1% speak it" else "about ${if (p % 1.0 == 0.0) p.toLong().toString() else p.toString()}% speak it"
        "${it.s("name")} (${listOf(note, share).filter { t -> t.isNotEmpty() }.joinToString(", ")})"
    }.ifEmpty { "not known" }

    private fun languages(c: Map<String, Any?>) = c["languages"].asList().map { it.asMap() }

    private fun about(c: Map<String, Any?>): String {
        val un = when (c.s("un")) { "member" -> "UN member"; "observer" -> "UN observer state"
            else -> "not a UN member (a territory, or not recognised by all)" }
        return listOf(c.s("short") + if (c.s("name") != c.s("short")) " (UN name: ${c.s("name")})" else "",
            "Region: ${c.s("region").ifEmpty { c.s("continent") }}. $un. Capital: ${c.s("capital").ifEmpty { "none" }}. Currency: ${c.s("currency")}.",
            "Population: ${n(people(c))} (UN ${if (c["population_year"].asLong() == year) "estimate for" else "count of"} ${c["population_year"].asLong()})",
            "Size: ${n(size(c))} km² (${miles(size(c))} sq mi${if (c.s("size_from") == "UN") "" else ", from " + c.s("size_from")}), ${one(density(c))} people per km²",
            "Languages: ${speaks(languages(c))}",
            "Land neighbours: " + c["neighbours"].asList().joinToString(", ") { x -> all.firstOrNull { it.s("code") == x }?.s("short") ?: x.asStr() }
                .ifEmpty { "none" }).joinToString("\n")
    }

    /** (text, whether it failed); the same words as country_facts in knowledge.py. */
    fun countryFacts(a: Map<String, Any?>): Pair<String, Boolean> {
        val source = "\n\nSource: population from the UN's World Population Prospects (estimate for $year); size from the UN's Demographic " +
            "Yearbook; official languages from the UN's list of country names; how many speak them from Unicode CLDR."
        val world = data["world"].asMap()
        val asked = a["countries"].asStr().split(Regex("[,;\n]")).map { it.trim() }.filter { it.isNotEmpty() }
        if (asked.isNotEmpty()) {
            val out = ArrayList<String>()
            val missing = ArrayList<String>()
            for (name in asked.take(12)) {
                val hit = find(name)
                val total = world.entries.firstOrNull { plain(it.key) == plain(name) }?.value
                if (hit.isNotEmpty()) hit.forEach { out += about(it) }
                else if (total != null) out += "$name: population ${n(total.asLong())} (UN estimate for $year)"
                else missing += name
            }
            if (missing.isNotEmpty()) out += "Not in the list of countries: " + missing.joinToString(", ")
            return out.joinToString("\n\n") + (if (missing.size < asked.size) source else "") to (missing.size == asked.size)
        }
        fun has(text: String, words: String) = " $words " in " $text "
        val language = plain(a["language"].asStr())
        val region = plain(a["region"].asStr())
        var found = all
        if (language.isNotEmpty()) found = found.filter { c -> languages(c).any { has(plain(it.s("name")), language) } }
        if (region.isNotEmpty() && region != "world") found = found.filter { c ->
            val land = c.s("continent")
            has(plain("${c.s("region")} $land" + (if ("America" in land) " Americas America" else "") +
                (if (land == "Northern America" || c.s("region") in setOf("Central America", "Caribbean")) " North America" else "")), region)
        }
        if (found.isEmpty()) return "No country fits that. Regions are named like Europe, Western Africa or South America; languages like Portuguese." to true
        val key: (Map<String, Any?>) -> Double = when (a["sort"].asStr().lowercase().trim()) {
            "size" -> ::size; "density" -> ::density; else -> { c -> people(c).toDouble() } }
        found = if (a["smallest"].asBool()) found.sortedBy(key) else found.sortedByDescending(key)
        val limit = a["limit"].asDouble(15.0).toInt().let { if (it == 0) 15 else it }.coerceIn(1, 60)
        val rows = found.take(limit).withIndex().joinToString("\n") { (i, c) ->
            val note = when (c.s("un")) { "member" -> ""; "observer" -> " (UN observer)"; else -> " (not a UN member)" }
            "${i + 1}. ${c.s("short")}$note: ${n(people(c))} people, ${n(size(c))} km², ${one(density(c))} per km²" +
                if (language.isEmpty()) "" else ", " + speaks(languages(c).filter { has(plain(it.s("name")), language) })
        }
        return "${found.size} countries and territories fit, ${found.count { it.s("un") == "member" }} of them UN members. World population: " +
            "${n(world["World"].asLong())}.\n$rows" + (if (found.size > limit) "\n…and ${found.size - limit} more" else "") + source to false
    }
}
