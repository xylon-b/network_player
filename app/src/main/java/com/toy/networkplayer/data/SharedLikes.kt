package com.toy.networkplayer.data

import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/**
 * PC 공유폴더 맨 위에 두는 좋아요 파일(`.networkplayer_likes.json`, 숨김 파일).
 * 폰, TV, PC 앱이 같은 파일을 읽고 써서 좋아요를 같이 쓴다. 형식은 docs/shared-likes.md.
 *
 * 합치는 규칙: 항목마다 가장 최근에 일어난 일(좋아요 켬 / 끔)이 이긴다.
 * 파일은 확장자를 뺀 경로로 맞춘다. PC에서 `영상.mkv`를 다시 인코딩해 `영상.mp4`로 바꿔도 같은 좋아요다.
 */
object SharedLikes {
    const val FILE_NAME = ".networkplayer_likes.json"
    private const val FORMAT = "networkplayer-likes"
    private const val MIN_INTERVAL_MS = 60_000L

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val lock = Mutex()
    private val known = mutableMapOf<String, ServerConfig>()
    private val lastSync = mutableMapOf<String, Long>()
    private val pending = mutableMapOf<String, Job>()

    /** 공유폴더 안 경로를 맞춰 보는 키. 소문자, 구분자는 '\', 파일은 확장자를 뺀다. */
    fun pathKey(path: String, isDirectory: Boolean): String {
        val p = path.replace('/', '\\').trim('\\').lowercase()
        if (isDirectory) return "dir|$p"
        val name = p.substringAfterLast('\\')
        val dot = name.lastIndexOf('.')
        return if (dot > 0) p.substring(0, p.length - (name.length - dot)) else p
    }

    private fun id(server: ServerConfig) = Favorites.shareKey(server.id, server.share)

    private fun usable(server: ServerConfig) = !server.isLocal && server.share.isNotBlank()

    /** 이 공유폴더를 알고 있게 한다(이 기기에서 좋아요를 바꿨을 때 어디에 쓸지 알아야 해서). */
    fun register(server: ServerConfig) {
        if (usable(server)) synchronized(known) { known[id(server)] = server }
    }

    /** 이 기기에서 좋아요가 바뀌었다. 잠깐 모았다가 PC 파일에 쓴다. */
    fun changed(serverId: String, share: String) {
        val k = Favorites.shareKey(serverId, share)
        val server = synchronized(known) { known[k] } ?: return
        synchronized(pending) {
            pending[k]?.cancel()
            pending[k] = scope.launch {
                delay(1500)
                runCatching { sync(server, force = true) }
            }
        }
    }

    /** 최근에 맞춰 보지 않았으면 PC 파일과 합친다. 실패해도 조용히 넘어간다(다음에 다시). */
    fun syncSoon(server: ServerConfig) {
        if (!usable(server)) return
        register(server)
        scope.launch { runCatching { sync(server, force = false) } }
    }

    /** PC 좋아요 파일과 이 기기의 좋아요를 합친다. 바뀌었으면 true. */
    suspend fun sync(server: ServerConfig, force: Boolean): Boolean = lock.withLock {
        if (!usable(server)) return false
        register(server)
        val k = id(server)
        if (!force && System.currentTimeMillis() - (lastSync[k] ?: 0L) < MIN_INTERVAL_MS) return false
        val bytes = withContext(Dispatchers.IO) { SmbRepository.readSmallFile(server, FILE_NAME) }
        val remote = bytes?.let { runCatching { parse(String(it, Charsets.UTF_8)) }.getOrNull() } ?: Doc(emptyMap(), emptyMap())

        val local = Favorites.inShare(server.id, server.share)
        val localRemoved = Favorites.removedInShare(server.id, server.share)

        val likes = mutableMapOf<String, Like>()
        val removed = mutableMapOf<String, Long>()
        for (key in local.keys + localRemoved.keys + remote.likes.keys + remote.removed.keys) {
            val addL = local[key]?.let { Like(it.path, it.isDirectory, it.addedAt) }
            val addR = remote.likes[key]
            val add = listOfNotNull(addL, addR).maxByOrNull { it.added }
            val gone = maxOf(localRemoved[key] ?: 0L, remote.removed[key] ?: 0L)
            if (add != null && add.added >= gone) {
                // 이 기기의 경로가 더 정확하다(다시 인코딩 뒤 옮겨 붙였을 수 있음).
                likes[key] = addL?.copy(added = add.added) ?: add
            } else if (gone > 0) {
                removed[key] = gone
            }
        }

        val toAdd = likes.filterKeys { it !in local }.map { (_, l) ->
            Favorite(
                name = l.path.replace('/', '\\').substringAfterLast('\\'),
                path = l.path.replace('/', '\\').trim('\\'),
                size = 0L,
                serverId = server.id,
                share = server.share,
                addedAt = l.added,
                isDirectory = l.dir,
            )
        }
        val toDrop = local.keys.filter { it !in likes }
        if (toAdd.isNotEmpty() || toDrop.isNotEmpty() || removed.keys.any { it !in localRemoved }) {
            withContext(Dispatchers.Main) { Favorites.applyRemote(server, toAdd, toDrop, removed) }
        }

        val merged = Doc(likes, removed)
        val text = write(merged)
        val changed = bytes == null || merged != remote
        if (changed) {
            // 읽기 전용 공유폴더면 쓰기는 실패한다. 그래도 읽은 좋아요는 반영됐다.
            runCatching { withContext(Dispatchers.IO) { SmbRepository.writeSmallFile(server, FILE_NAME, text.toByteArray(Charsets.UTF_8), hidden = true) } }
        }
        lastSync[k] = System.currentTimeMillis()
        toAdd.isNotEmpty() || toDrop.isNotEmpty()
    }

    data class Like(val path: String, val dir: Boolean, val added: Long)

    data class Doc(val likes: Map<String, Like>, val removed: Map<String, Long>)

    fun parse(text: String): Doc {
        val o = JSONObject(text)
        val likes = mutableMapOf<String, Like>()
        val arr = o.optJSONArray("likes") ?: JSONArray()
        for (i in 0 until arr.length()) {
            val x = arr.getJSONObject(i)
            val path = x.optString("path")
            if (path.isBlank()) continue
            val like = Like(path, x.optBoolean("dir"), x.optLong("added"))
            val key = pathKey(path, like.dir)
            if ((likes[key]?.added ?: -1L) < like.added) likes[key] = like
        }
        val removed = mutableMapOf<String, Long>()
        val rem = o.optJSONArray("removed") ?: JSONArray()
        for (i in 0 until rem.length()) {
            val x = rem.getJSONObject(i)
            val key = x.optString("key")
            if (key.isBlank()) continue
            removed[key] = maxOf(removed[key] ?: 0L, x.optLong("at"))
        }
        return Doc(likes, removed)
    }

    fun write(doc: Doc): String {
        val likes = JSONArray()
        doc.likes.values.sortedBy { it.path.lowercase() }.forEach {
            likes.put(JSONObject().put("path", it.path).put("dir", it.dir).put("added", it.added))
        }
        val removed = JSONArray()
        doc.removed.entries.sortedBy { it.key }.forEach { removed.put(JSONObject().put("key", it.key).put("at", it.value)) }
        return JSONObject()
            .put("format", FORMAT)
            .put("version", 1)
            .put("likes", likes)
            .put("removed", removed)
            .toString(2)
    }
}
