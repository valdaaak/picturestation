// SPDX-License-Identifier: GPL-3.0-or-later
package org.picturestation.app.data

import android.net.Uri
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.FormBody
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Talks to Picturestation: the DS photo API (docs/protocol.md) and the pairing endpoints /api/tv/code and /api/tv/poll.
 * The session travels like the DS photo app's: X-SYNO-TOKEN header on calls, PHPSESSID in image and
 * video URLs. OkHttp's user agent has no "Mozilla", so the server treats us as an app.
 */
class Api(private val store: Store) {
    enum class Kind { NETWORK, BAD, SESSION, API }
    class ApiException(val kind: Kind, val code: Int = 0, msg: String = kind.name) : Exception(msg)

    /** The active gallery's base URL and session (see Store). */
    val server: String get() = store.server
    val sid: String get() = store.sid

    /** Marks a request that must carry no session (pairing, probing an address). */
    private object NoSession

    /** The one HTTP client of the app: it adds the active gallery's session header to every request that goes
     *  to its host (thumbnails through Coil, videos through Media3, the updater) unless the call set its own. */
    val client: OkHttpClient = OkHttpClient.Builder()
        .connectTimeout(15, TimeUnit.SECONDS).readTimeout(40, TimeUnit.SECONDS)
        .addInterceptor { chain ->
            val req = chain.request()
            val host = Uri.parse(server).host
            if (req.header("X-SYNO-TOKEN") == null && req.tag(NoSession::class.java) == null
                && sid.isNotEmpty() && host != null && req.url.host.equals(host, ignoreCase = true))
                chain.proceed(req.newBuilder().header("X-SYNO-TOKEN", sid).build())
            else chain.proceed(req)
        }.build()

    /** POST form to `path` on `base` with the session `sid` (defaults: the active gallery; "" = none). Returns the JSON body. */
    suspend fun post(path: String, params: Map<String, String>, base: String = server, sid: String = this.sid): JSONObject =
        withContext(Dispatchers.IO) {
            val form = FormBody.Builder().also { b -> params.forEach { (k, v) -> b.add(k, v) } }.build()
            val req = Request.Builder().url(base + path).post(form)
                .also { if (sid.isNotEmpty()) it.header("X-SYNO-TOKEN", sid) else it.tag(NoSession::class.java, NoSession) }
                .build()
            val resp = try { client.newCall(req).execute() } catch (e: IOException) { throw ApiException(Kind.NETWORK) }
            resp.use {
                val text = it.body?.string() ?: ""
                if (it.header("x-request-error") == "error_timeout") throw ApiException(Kind.SESSION)
                val j = try { JSONObject(text) } catch (e: Exception) { throw ApiException(Kind.BAD, it.code) }
                if (it.code >= 400) throw ApiException(Kind.BAD, it.code, j.optString("error", "HTTP ${it.code}"))
                j
            }
        }

    /** DS photo API call; returns `data`. */
    suspend fun call(script: String, api: String, method: String, params: Map<String, String> = emptyMap(),
                     base: String = server, sid: String = this.sid): JSONObject {
        val p = HashMap<String, String>(params)
        p["api"] = api; p["method"] = method; p["version"] = "1"
        val j = post("/photo/webapi/$script", p, base, sid)
        if (!j.optBoolean("success")) throw ApiException(Kind.API, j.optJSONObject("error")?.optInt("code") ?: 0)
        return j.optJSONObject("data") ?: j.optJSONArray("data")?.let { JSONObject().put("items", it) } ?: JSONObject()
    }

    /** True when `base` answers like Picturestation / Photo Station. */
    suspend fun isServer(base: String): Boolean {
        val d = call("query.php", "SYNO.API.Info", "query", mapOf("query" to "all"), base, "")
        return d.has("SYNO.PhotoStation.Auth")
    }

    /** Pairing of a gallery at `base`: a code to show, then polling until someone approves it there. */
    suspend fun pairCode(deviceName: String, base: String): JSONObject = post("/api/tv/code", mapOf("name" to deviceName), base, "")
    suspend fun pairPoll(token: String, base: String): JSONObject = post("/api/tv/poll", mapOf("token" to token), base, "")

    suspend fun info(): JSONObject = call("info.php", "SYNO.PhotoStation.Info", "getinfo")

    /** Who the session belongs to; the name is "" when the session is gone. */
    data class Auth(val username: String, val isAdmin: Boolean, val allowComment: Boolean = false)
    suspend fun checkAuth(): Auth = call("auth.php", "SYNO.PhotoStation.Auth", "checkauth").let {
        Auth(it.optString("username", ""), it.optBoolean("is_admin", false), it.optBoolean("allow_comment", false))
    }

    /** Ends a session; by default the active gallery's, or the one given (a gallery being removed). */
    suspend fun logout(base: String = server, sid: String = this.sid) {
        runCatching { call("auth.php", "SYNO.PhotoStation.Auth", "logout", emptyMap(), base, sid) }
    }

    /** Albums and items of an album (null = the root). Returns the items and the total. */
    suspend fun listAlbum(albumId: String?, offset: Int, limit: Int, sortBy: String, sortDir: String): Pair<List<Item>, Int> {
        val p = hashMapOf("type" to "album,photo,video", "offset" to "$offset", "limit" to "$limit",
            "sort_by" to sortBy, "sort_direction" to sortDir, "additional" to "thumb_size,video_codec")
        if (albumId != null) p["id"] = albumId
        val d = call("album.php", "SYNO.PhotoStation.Album", "list", p)
        return parseItems(d.optJSONArray("items")) to d.optInt("total", 0)
    }

    /** Newest photos and videos of the whole gallery. */
    suspend fun listLatest(offset: Int, limit: Int): Pair<List<Item>, Int> {
        val d = call("photo.php", "SYNO.PhotoStation.Photo", "list", mapOf("type" to "photo,video",
            "offset" to "$offset", "limit" to "$limit", "sort_by" to "takendate", "sort_direction" to "desc",
            "additional" to "thumb_size,video_codec"))
        return parseItems(d.optJSONArray("items")) to d.optInt("total", 0)
    }

    /** Photos and videos of a tag, person or place (`tag_...`) or of a smart album (`smart_...`), newest first. */
    suspend fun listGroup(groupId: String, offset: Int, limit: Int): Pair<List<Item>, Int> {
        val d = call("photo.php", "SYNO.PhotoStation.Photo", "list", mapOf("type" to "photo,video",
            "offset" to "$offset", "limit" to "$limit", "sort_by" to "takendate", "sort_direction" to "desc",
            "additional" to "thumb_size,video_codec",
            (if (groupId.startsWith("smart_")) "filter_smart" else "filter_tag") to groupId))
        return parseItems(d.optJSONArray("items")) to d.optInt("total", 0)
    }

    /** Tags of one kind: desc (description tags), geo (places) or people. */
    suspend fun tags(type: String): List<Item> =
        parseItems(call("tag.php", "SYNO.PhotoStation.Tag", "list", mapOf("type" to type, "limit" to "5000")).optJSONArray("tags"))

    suspend fun smartAlbums(): List<Item> =
        parseItems(call("smart_album.php", "SYNO.PhotoStation.SmartAlbum", "list").optJSONArray("smart_albums"))

    /** One item with its people and place. */
    /** The Best Foto heart: an administrator tags the photo at once, anyone else files a suggestion (or takes it back).
     *  Returns the new state ("best": 0, 1, 2) and how the write to Synology Photos went ("synology"). */
    suspend fun setBest(id: String, on: Boolean): JSONObject =
        call("best.php", "SYNO.PhotoStation.Best", "set", mapOf("id" to id, "value" to if (on) "1" else "0"))

    suspend fun details(id: String): Item? {
        val d = call("photo.php", "SYNO.PhotoStation.Photo", "getinfo", mapOf("id" to id, "additional" to "tags,video_codec,thumb_size"))
        return parseItems(d.optJSONArray("items")).firstOrNull()
    }

    /** URLs carry no session: the client's interceptor sends it in a header. */
    private fun withSid(u: Uri.Builder): String = u.build().toString()

    /** Thumbnail URL: size small (320 px), large (1280 px) or preview (160 px). */
    fun thumbUrl(item: Item, size: String): String {
        val u = Uri.parse("$server/photo/webapi/thumb.php").buildUpon()
            .appendQueryParameter("api", "SYNO.PhotoStation.Thumb").appendQueryParameter("method", "get")
            .appendQueryParameter("version", "1").appendQueryParameter("id", item.id).appendQueryParameter("size", size)
        item.thumbMtime?.let { u.appendQueryParameter("mtime", it) }
        item.sig?.let { u.appendQueryParameter("sig", it) }
        return withSid(u)
    }

    /** Video URL. `variant` "web" = the original or the NAS conversion (players honour the rotation flag);
     *  "tv" = additionally an upright copy for players that do not. */
    fun videoUrl(item: Item, variant: String = "web"): String = videoUrl(item.id, variant)

    /** Video URL by id, for example the motion of a Live Photo (`Item.live`). */
    fun videoUrl(id: String, variant: String = "web"): String {
        val u = Uri.parse("$server/photo/webapi/download.php").buildUpon()
            .appendQueryParameter("api", "SYNO.PhotoStation.Download").appendQueryParameter("method", "getvideo")
            .appendQueryParameter("version", "1").appendQueryParameter("id", id).appendQueryParameter("variant", variant)
        return withSid(u)
    }

    /** The original photo file. */
    fun originalUrl(item: Item): String {
        val u = Uri.parse("$server/photo/webapi/download.php").buildUpon()
            .appendQueryParameter("api", "SYNO.PhotoStation.Download").appendQueryParameter("method", "getphoto")
            .appendQueryParameter("version", "1").appendQueryParameter("id", item.id).appendQueryParameter("size", "original")
        return withSid(u)
    }

    companion object {
        /** "photos.example.com/" -> "https://photos.example.com"; a typed scheme is kept. Plain http is never
         *  tried on its own: the user has to ask for it (see SetupScreen), so that nobody on the way can
         *  downgrade the connection. */
        fun normalize(typed: String): String? {
            val s = typed.trim().trimEnd('/')
            if (s.isEmpty()) return null
            if (s.startsWith("http://") || s.startsWith("https://")) return s
            return "https://" + s.trimStart('/')
        }
    }
}
