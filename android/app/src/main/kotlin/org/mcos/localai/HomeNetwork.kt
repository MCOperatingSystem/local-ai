// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.ParcelFileDescriptor
import android.system.Os
import android.system.OsConstants
import org.mcos.localai.core.Home
import org.mcos.localai.core.Json
import org.mcos.localai.core.Paired
import org.mcos.localai.core.Problem
import org.mcos.localai.core.Wire
import org.mcos.localai.core.asBool
import org.mcos.localai.core.asList
import org.mcos.localai.core.asMap
import org.mcos.localai.core.asStr
import java.io.File
import java.io.FileInputStream
import java.io.FileOutputStream

/** Where the AI at home is, or what's missing before the phone can use it. */
sealed interface Place {
    data class Found(val homes: List<Home>) : Place
    data object NoServerLink : Place
    data object OldServerLink : Place
    /** Server Link asks once whether this app may use the AI. */
    data object NeedsYes : Place
    data object NoNetwork : Place
    /** The network has no connected AI; why: what the computer that should be one says. */
    data class NoAi(val why: String) : Place
}

/** Finds the AI on the home network: through Server Link on this phone, or a home PC connected with a code. */
class HomeNetwork(private val context: Context) {
    val paired = Paired(File(context.filesDir, "home-pc.json"))

    companion object {
        const val SERVER_LINK = "org.mcos.serverlink"
        const val DOWNLOAD = "https://github.com/MCOperatingSystem/Server-Link/releases/latest"
        val ALLOW: Intent get() = Intent("org.mcos.serverlink.ALLOW_AI").setPackage(SERVER_LINK)
        private val AI = Uri.parse("content://org.mcos.serverlink.ai")
    }

    fun look(): Place {
        val byCode = listOfNotNull(paired.home())
        val link = serverLink()
        return when {
            link is Place.Found -> Place.Found(byCode + link.homes)
            byCode.isNotEmpty() -> Place.Found(byCode)
            else -> link
        }
    }

    private fun installed() = try { context.packageManager.getPackageInfo(SERVER_LINK, 0); true } catch (e: PackageManager.NameNotFoundException) { false }

    private fun ask(method: String, arg: String?): Bundle? = try {
        context.contentResolver.call(AI, method, arg, null)
    } catch (e: Exception) {  // (it isn't there, or it stopped just now)
        null
    }

    private fun serverLink(): Place {
        val said = ask("status", null)?.getString("json") ?: return if (installed()) Place.OldServerLink else Place.NoServerLink
        val d = try { Json.obj(said) } catch (e: Json.Error) { return Place.OldServerLink }
        if (!d["allowed"].asBool()) return Place.NeedsYes
        if (!d["network"].asBool()) return Place.NoNetwork
        val ais = d["ais"].asList().map { it.asMap() }
        val ready = ais.filter { it["ready"].asBool() }
        if (ready.isEmpty()) return Place.NoAi(ais.firstOrNull()?.let { a ->
            a["problem"].asStr().ifEmpty { "The AI on ${a["name"].asStr()} is starting." } }.orEmpty())
        return Place.Found(ready.map { Linked(it["id"].asStr(), it["name"].asStr(), it["specs"].asMap()) })
    }

    private inner class Linked(override val id: String, override val name: String, override val specs: Map<String, Any?>) : Home {
        override fun open(): Wire {
            val b = ask("open", id) ?: throw Problem("Server Link on this phone isn't answering. Open it once and try again.")
            b.getString("error")?.let { throw Problem(it) }
            b.classLoader = ParcelFileDescriptor::class.java.classLoader
            @Suppress("DEPRECATION")
            val s = (if (Build.VERSION.SDK_INT >= 33) b.getParcelable("stream", ParcelFileDescriptor::class.java)
                else b.getParcelable<ParcelFileDescriptor>("stream")) ?: throw Problem("Server Link on this phone isn't answering.")
            return Wire(FileInputStream(s.fileDescriptor), FileOutputStream(s.fileDescriptor)) {
                // (shut down first: that wakes whoever is still reading)
                try { Os.shutdown(s.fileDescriptor, OsConstants.SHUT_RDWR) } catch (e: Exception) { }
                s.close()
            }
        }
    }
}
