// SPDX-License-Identifier: GPL-3.0-or-later
package org.mcos.localai

import android.app.Application
import android.graphics.Bitmap
import android.graphics.ImageDecoder
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.SystemClock
import android.provider.OpenableColumns
import android.provider.Settings
import android.util.Base64
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateListOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.mcos.localai.core.Assistant
import org.mcos.localai.core.Attached
import org.mcos.localai.core.Call
import org.mcos.localai.core.Chat
import org.mcos.localai.core.Chats
import org.mcos.localai.core.Entry
import org.mcos.localai.core.Home
import org.mcos.localai.core.Json
import org.mcos.localai.core.Model
import org.mcos.localai.core.Models
import org.mcos.localai.core.Msg
import org.mcos.localai.core.Problem
import org.mcos.localai.core.Runner
import org.mcos.localai.core.Stopped
import org.mcos.localai.core.asDouble
import java.io.ByteArrayOutputStream
import java.io.File
import java.text.DateFormat
import java.util.Date

class App : Application() {
    lateinit var mcos: Mcos

    override fun onCreate() {
        super.onCreate()
        mcos = Mcos(this)
    }
}

/** Everything the screens show, and what they can do. It outlives the screens, so an answer goes on
 *  while the phone is turned. Everything here is called on the main thread. */
class Mcos(private val app: Application) {
    val network = HomeNetwork(app)
    private val chats = Chats(File(app.filesDir, "chats"))
    private val prefs = app.getSharedPreferences("mcos", 0)
    private val main = Handler(Looper.getMainLooper())
    private val day get() = DateFormat.getDateInstance(DateFormat.FULL, java.util.Locale.ENGLISH).format(Date())

    /** What was found last; null until the first look is done. */
    var place by mutableStateOf<Place?>(null)
    var home by mutableStateOf<Home?>(null)
    /** null: not known yet. */
    var models by mutableStateOf<List<Model>?>(null)
    var model by mutableStateOf<Model?>(null)
    /** Why the home computer can't be used right now, or "". */
    var trouble by mutableStateOf("")
    /** Once it worked, the app opens in the chat, also when the PC is off. */
    var begun by mutableStateOf(prefs.getBoolean("begun", false))
    var looking by mutableStateOf(false)

    var chat by mutableStateOf(chats.fresh(day))
    var entries by mutableStateOf(chats.list())
    val adding = mutableStateListOf<Attached>()
    /** Sent while an answer was still being written: they go one by one once it's done. */
    val waiting = mutableStateListOf<Msg>()
    var busy by mutableStateOf(false)
    var writing by mutableStateOf("")
    var working by mutableStateOf<Call?>(null)
    /** The AI is still being loaded on the computer. */
    var waking by mutableStateOf(false)
    var problem by mutableStateOf("")
    private var stop: Runner.Stop? = null

    /** How far the download of a first model is (0..1), or null. */
    var download by mutableStateOf<Float?>(null)
    private var downloadStop: Runner.Stop? = null

    private fun background(work: () -> Unit) = Thread(work, "mcos").apply { isDaemon = true }.start()
    private fun ui(work: () -> Unit) { main.post(work) }

    // --- the home network ---------------------------------------------------------------------------

    fun look() {
        if (looking) return
        looking = true
        val want = prefs.getString("home", "")
        background {
            val p = network.look()
            val h = (p as? Place.Found)?.let { f -> f.homes.firstOrNull { it.id == want } ?: f.homes.first() }
            var why = ""
            val m = try { h?.let { Models.forTalking(Models.shown(Runner(it).there(), it.specs, speeds(it))) } } catch (e: Problem) { why = e.message.orEmpty(); null }
                catch (e: Runner.Refused) { why = e.why; null }
            ui {
                looking = false
                place = p
                trouble = why
                home = h
                if (m != null) {
                    models = m
                    model = m.firstOrNull { it.tag == prefs.getString("model", "") } ?: Models.first(m)
                    if (m.isNotEmpty() && !begun) { begun = true; prefs.edit().putBoolean("begun", true).apply() }
                } else if (h == null) { models = null; model = null }
            }
        }
    }

    val ready get() = home != null && model != null && trouble.isEmpty()

    fun use(h: Home) { prefs.edit().putString("home", h.id).apply(); models = null; model = null; home = h; look() }

    /** How fast each AI answered on that computer, so its speed rating is what really happened. */
    private fun speeds(h: Home): Map<String, Double> = try {
        Json.obj(prefs.getString("speeds " + h.id, "{}")!!).mapValues { it.value.asDouble() }
    } catch (e: Json.Error) { emptyMap() }

    private fun measured(h: Home, tag: String, speed: Double) {
        val all = speeds(h)
        prefs.edit().putString("speeds " + h.id, Json.dumps(all + (tag to (all[tag]?.let { (it + speed) / 2 } ?: speed)))).apply()
    }

    private var warmed = ""
    private var warmedAt = 0L

    /** They started typing: the AI gets ready for the question. */
    fun warm() {
        val h = home ?: return
        val m = model ?: return
        if (busy || !ready) return
        val what = "${h.id} ${m.tag} ${chat.id}"
        val now = SystemClock.elapsedRealtime()
        if (what == warmed && now - warmedAt < 300_000) return
        warmed = what
        warmedAt = now
        val c = chat
        background { try { Assistant(Runner(h)).warm(m.tag, c, Runner.Stop()) } catch (e: Exception) { } }  // (the question itself says what's wrong)
    }

    fun use(m: Model) { model = m; prefs.edit().putString("model", m.tag).apply() }

    fun pair(code: String, address: String, done: (String) -> Unit) = background {
        val me = Settings.Global.getString(app.contentResolver, Settings.Global.DEVICE_NAME) ?: Build.MODEL
        val why = try { network.paired.connect(code, address, me); "" } catch (e: Problem) { e.message.orEmpty() }
        ui { if (why.isEmpty()) { prefs.edit().putString("home", "code").apply(); look() }; done(why) }
    }

    fun unpair() { network.paired.forget(); models = null; model = null; home = null; look() }

    /** Gets the home computer its first model. */
    fun get(pick: Models.Pick) {
        val h = home ?: return
        val s = Runner.Stop()
        downloadStop = s
        download = 0f
        problem = ""
        background {
            var last = 0L
            val why = try {
                Runner(h).pull(pick.tag, s) { done, total ->
                    // (the small files at the end would make it jump back)
                    if (total > 100_000_000 && System.currentTimeMillis() - last > 300) { last = System.currentTimeMillis(); ui { if (download != null) download = done.toFloat() / total } }
                }
                ""
            } catch (e: Stopped) { "" } catch (e: Problem) { "${e.message} You can also open MCOS AI on ${h.name}: it downloads one by itself." }
            ui { download = null; problem = why; look() }
        }
    }

    fun stopDownload() { downloadStop?.stop() }

    // --- chats --------------------------------------------------------------------------------------

    fun newChat() { stop(); chat = chats.fresh(day); adding.clear(); waiting.clear(); problem = "" }

    fun open(id: String) {
        if (id == chat.id) return
        stop()
        chats.load(id)?.let { chat = it; problem = ""; adding.clear(); waiting.clear() }
    }

    fun find(words: String) = chats.search(words)

    fun rename(id: String, title: String) {
        if (title.isBlank()) return
        chats.rename(id, title.trim())
        if (chat.id == id) chat = chat.copy(title = title.trim())
        entries = chats.list()
    }

    fun delete(id: String) {
        if (chat.id == id) newChat()
        chats.delete(id)
        entries = chats.list()
    }

    fun send(text: String) {
        if (!busy && !ready) return
        val m = Msg("user", text.trim(), adding.toList())
        if (m.text.isEmpty() && m.files.isEmpty()) return
        adding.clear()
        if (busy) waiting += m else say(m)
    }

    /** Stops the answer and sends this waiting one. */
    fun sendNow(at: Int) {
        if (!ready || at !in waiting.indices) return
        stop()
        say(waiting.removeAt(at))
    }

    private fun say(m: Msg) {
        keep(chat.copy(title = chat.title.ifEmpty { Chats.titleOf(m) }, messages = chat.messages + m))
        answer()
    }

    /** Answers the last message again. */
    fun retry() {
        if (busy || !ready) return
        val last = chat.messages.indexOfLast { it.role == "user" }
        if (last < 0) return
        keep(chat.copy(messages = chat.messages.take(last + 1)))
        answer()
    }

    private fun keep(now: Chat) { chat = now; chats.save(now); entries = chats.list() }

    private fun answer() {
        val h = home ?: return
        val m = model ?: return
        val s = Runner.Stop()
        stop = s
        busy = true
        writing = ""
        working = null
        waking = false
        problem = ""
        val asked = chat
        fun mine() = stop === s
        background {
            val text = StringBuilder()
            var shown = 0L
            var awake = true
            val why = try {
                Assistant(Runner(h).apply { onSpeed = { tag, speed -> measured(h, tag, speed) } }).answer(m.tag, asked, s, object : Assistant.Events {
                    override fun piece(kind: String, text2: String) {
                        if (!awake) { awake = true; ui { if (mine()) waking = false } }
                        if (kind != "text") return
                        text.append(text2)
                        val now = System.currentTimeMillis()
                        if (now - shown < 60) return  // (often enough to read along)
                        shown = now
                        val t = text.toString()
                        ui { if (mine()) writing = t }
                    }
                    override fun message(m: Msg) {
                        text.setLength(0)
                        ui { if (mine()) { writing = ""; working = null; keep(chat.copy(messages = chat.messages + m)) } }
                    }
                    override fun working(c: Call) = ui { if (mine()) { working = c; waking = false } }
                    override fun waking() { awake = false; ui { if (mine()) waking = true } }
                })
                ""
            } catch (e: Stopped) { "" } catch (e: Problem) { e.message.orEmpty() } catch (e: Exception) { "Something went wrong: ${e.message ?: e}" }
            ui { if (mine()) { busy = false; working = null; problem = why; writing = ""; stop = null
                // (after a problem or a stop they wait for the person)
                if (why.isEmpty()) sendNow(0)
            } }
        }
    }

    /** Stops the answer and keeps what's written so far. */
    fun stop() {
        val s = stop ?: return
        stop = null
        background { s.stop() }  // (hanging up is a network call)
        if (writing.isNotBlank()) keep(chat.copy(messages = chat.messages + Msg("assistant", writing)))
        busy = false
        writing = ""
        working = null
    }

    // --- pictures and files ---------------------------------------------------------------------------

    fun add(uris: List<Uri>) = background {
        for (u in uris.take(8)) {
            val a = try { read(u) } catch (e: Problem) { ui { problem = e.message.orEmpty() }; null }
                catch (e: Exception) { ui { problem = "That file couldn't be opened." }; null }
            if (a != null) ui { adding += a }
        }
    }

    private fun read(u: Uri): Attached {
        val r = app.contentResolver
        val name = r.query(u, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null } ?: "file"
        if (r.getType(u).orEmpty().startsWith("image/")) {
            val b = ImageDecoder.decodeBitmap(ImageDecoder.createSource(r, u)) { d, info, _ ->
                d.allocator = ImageDecoder.ALLOCATOR_SOFTWARE
                val big = maxOf(info.size.width, info.size.height)
                if (big > 1280) d.setTargetSize(maxOf(1, info.size.width * 1280 / big), maxOf(1, info.size.height * 1280 / big))
            }
            val out = ByteArrayOutputStream()
            b.compress(Bitmap.CompressFormat.JPEG, 85, out)
            return Attached(name, true, Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP))
        }
        val raw = r.openInputStream(u)!!.use { inp ->
            val out = ByteArrayOutputStream()
            val buf = ByteArray(16384)
            while (out.size() <= LIMIT) { val n = inp.read(buf); if (n < 0) break; out.write(buf, 0, n) }
            out.toByteArray()
        }
        if (raw.size > LIMIT) throw Problem("$name is too long. Text files can have up to ${LIMIT / 1000} KB.")
        val text = try { Charsets.UTF_8.newDecoder().decode(java.nio.ByteBuffer.wrap(raw)).toString() } catch (e: java.nio.charset.CharacterCodingException) { "\u0000" }
        if ('\u0000' in text) throw Problem("$name can't be read here. Pictures and text files work.")
        return Attached(name, false, text)
    }

    private companion object { const val LIMIT = 40_000 }
}
