package com.toy.networkplayer.data

import android.content.Context
import androidx.compose.runtime.mutableStateMapOf
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.Executors

/** 하트(좋아요)를 누른 파일 하나. 다시 열 수 있게 서버와 위치를 같이 기억한다. */
data class Favorite(
    val name: String,
    val path: String,
    val size: Long,
    val serverId: String,
    val share: String,
    val addedAt: Long,
    val isDirectory: Boolean = false,
) {
    val entry: SmbEntry get() = SmbEntry(name = name, path = path, isDirectory = isDirectory, size = size)
}

/**
 * 좋아요 목록. 앱 내부 파일(favorites.json)에 저장하고, PC 공유폴더의 좋아요 파일과 합친다([SharedLikes]).
 * 파일은 확장자를 뺀 이름이 같으면 같은 파일로 본다. PC에서 다시 인코딩해 `영상.mkv`가 `영상.mp4`가 돼도 좋아요가 이어지게.
 * 폴더는 이름이 겹치기 쉬워서 경로로 구분한다. 화면에서 바로 반영되도록 Compose 상태로 들고 있는다.
 */
object Favorites {
    private val items = mutableStateMapOf<String, Favorite>()
    /** 좋아요를 끈 기록(공유 키 → 시각). PC 좋아요 파일과 합칠 때 다시 살아나지 않게. */
    private val removed = mutableMapOf<String, Long>()
    private val writer = Executors.newSingleThreadExecutor()
    private var file: File? = null
    private var removedFile: File? = null

    fun init(context: Context) {
        if (file != null) return
        val f = File(context.filesDir, "favorites.json")
        file = f
        runCatching {
            if (f.exists()) {
                val arr = JSONArray(f.readText())
                for (i in 0 until arr.length()) {
                    val o = arr.getJSONObject(i)
                    val fav = Favorite(
                        name = o.getString("name"),
                        path = o.getString("path"),
                        size = o.optLong("size"),
                        serverId = o.getString("server"),
                        share = o.getString("share"),
                        addedAt = o.optLong("added"),
                        isDirectory = o.optBoolean("dir"),
                    )
                    items[keyOf(fav)] = fav
                }
            }
        }
        val rf = File(context.filesDir, "favorites_removed.json")
        removedFile = rf
        runCatching {
            if (rf.exists()) {
                val o = JSONObject(rf.readText())
                o.keys().forEach { k -> removed[k] = o.getLong(k) }
            }
        }
        lastShared = sharedSnapshot()
    }

    /** 확장자를 뺀 이름. 사진과 영상은 이름이 같아도 다른 것으로 본다. */
    private fun stemKey(entry: SmbEntry): String {
        val n = entry.name.lowercase()
        val stem = if (entry.kind == MediaKind.VIDEO || entry.kind == MediaKind.IMAGE) n.substringBeforeLast('.', n) else n
        return entry.kind.name.first() + "|" + stem
    }

    /** 공유폴더(서버+공유 이름) 안에서 한 항목을 가리키는 키. PC 좋아요 파일과 맞춰 볼 때 쓴다. */
    fun shareKey(serverId: String, share: String) = serverId + "|" + share.lowercase()

    fun syncKey(f: Favorite) = shareKey(f.serverId, f.share) + "|" + SharedLikes.pathKey(f.path, f.isDirectory)

    /** 이 공유폴더의 좋아요들(공유 키 → 좋아요). */
    fun inShare(serverId: String, share: String): Map<String, Favorite> =
        items.values.filter { it.serverId == serverId && it.share.equals(share, true) }.associateBy { SharedLikes.pathKey(it.path, it.isDirectory) }

    /** 이 공유폴더에서 좋아요를 끈 기록(경로 키 → 시각). */
    fun removedInShare(serverId: String, share: String): Map<String, Long> {
        val prefix = shareKey(serverId, share) + "|"
        return removed.filterKeys { it.startsWith(prefix) }.mapKeys { it.key.removePrefix(prefix) }
    }

    /** PC 좋아요 파일과 합친 결과를 반영한다. */
    fun applyRemote(server: ServerConfig, add: List<Favorite>, drop: List<String>, removedAt: Map<String, Long>) {
        var changed = false
        val local = inShare(server.id, server.share)
        drop.forEach { k -> local[k]?.let { items.remove(keyOf(it)); changed = true } }
        add.forEach { f -> if (!items.containsKey(keyOf(f))) { items[keyOf(f)] = f; changed = true } }
        val prefix = shareKey(server.id, server.share) + "|"
        removedAt.forEach { (k, at) -> if ((removed[prefix + k] ?: 0L) < at) { removed[prefix + k] = at; changed = true } }
        if (changed) save(notify = false)
    }

    /** 지난번 저장 때의 PC 공유 좋아요(공유 키 → 좋아요). 무엇이 빠지고 늘었는지 알아내는 데 쓴다. */
    private var lastShared: Map<String, Favorite> = emptyMap()

    private fun sharedSnapshot() = items.values.filter { it.serverId != ServerConfig.LOCAL_ID }.associateBy { syncKey(it) }

    private fun key(entry: SmbEntry) = if (entry.isDirectory) "dir|" + entry.path.lowercase() else stemKey(entry)

    private fun keyOf(f: Favorite) = key(f.entry)

    fun isFavorite(entry: SmbEntry): Boolean = items.containsKey(key(entry))

    /** 최근에 누른 것부터. */
    fun all(): List<Favorite> = items.values.sortedByDescending { it.addedAt }

    /** 좋아요를 켜거나 끈다. 켜졌으면 true. */
    fun toggle(server: ServerConfig, entry: SmbEntry): Boolean {
        SharedLikes.register(server)
        val k = key(entry)
        val on = if (items.remove(k) != null) {
            false
        } else {
            items[k] = Favorite(entry.name, entry.path, entry.size, server.id, server.share, System.currentTimeMillis(), entry.isDirectory)
            true
        }
        save()
        return on
    }

    fun remove(fav: Favorite) {
        items.remove(keyOf(fav))
        save()
    }

    /** 이름이 바뀐 파일/폴더를 따라간다. 폴더면 그 안에 든 좋아요의 경로도 고친다. */
    fun renamed(server: ServerConfig, old: SmbEntry, newPath: String) {
        SharedLikes.register(server)
        val newName = newPath.substringAfterLast(server.separator)
        val oldPrefix = old.path.lowercase() + server.separator
        val moved = items.entries.toList().mapNotNull { (k, f) ->
            val inShare = f.serverId == server.id && f.share == server.share
            when {
                k == key(old) && (inShare || !old.isDirectory) -> k to f.copy(name = newName, path = newPath)
                old.isDirectory && inShare && f.path.lowercase().startsWith(oldPrefix) ->
                    k to f.copy(path = newPath + f.path.substring(old.path.length))
                else -> null
            }
        }
        if (moved.isEmpty()) return
        moved.forEach { (k, _) -> items.remove(k) }
        moved.forEach { (_, f) -> items[keyOf(f)] = f }
        save()
    }

    /** 다시 인코딩해 이름·크기가 바뀐 파일로 좋아요를 옮긴다. 새 파일에 이미 좋아요가 있으면 옛 것만 뺀다. */
    fun relinked(server: ServerConfig, old: SmbEntry, found: SmbEntry) {
        SharedLikes.register(server)
        val fav = items.remove(key(old)) ?: return
        val k = key(found)
        if (!items.containsKey(k)) {
            items[k] = fav.copy(name = found.name, path = found.path, size = found.size, serverId = server.id, share = server.share)
        }
        save()
    }

    /** 지운 파일/폴더의 좋아요를 뺀다. 폴더면 안에 든 것들도. */
    fun deleted(server: ServerConfig, entry: SmbEntry) {
        SharedLikes.register(server)
        val prefix = entry.path.lowercase() + server.separator
        val gone = items.entries.filter { (k, f) ->
            k == key(entry) ||
                (entry.isDirectory && f.serverId == server.id && f.share == server.share && f.path.lowercase().startsWith(prefix))
        }.map { it.key }
        if (gone.isEmpty()) return
        gone.forEach { items.remove(it) }
        save()
    }

    /**
     * 저장한다. [notify]면 이 기기에서 바뀐 것이므로, 끈 좋아요를 기록하고 PC 좋아요 파일에도 알린다.
     */
    private fun save(notify: Boolean = true) {
        val f = file ?: return
        val now = sharedSnapshot()
        if (notify) {
            val t = System.currentTimeMillis()
            val gone = lastShared.keys - now.keys
            val added = now.keys - lastShared.keys
            gone.forEach { removed[it] = t }
            added.forEach { removed.remove(it) }
            (gone.mapNotNull { lastShared[it] } + added.mapNotNull { now[it] })
                .map { it.serverId to it.share }
                .distinct()
                .forEach { (id, share) -> SharedLikes.changed(id, share) }
        }
        lastShared = now
        // 오래된 '끔' 기록은 정리한다(반년).
        val cutoff = System.currentTimeMillis() - 180L * 24 * 3600 * 1000
        removed.entries.removeAll { it.value < cutoff }
        val removedSnapshot = removed.toMap()
        removedFile?.let { rf ->
            writer.execute { runCatching { rf.writeText(JSONObject(removedSnapshot).toString()) } }
        }
        val snapshot = items.values.toList()
        writer.execute {
            runCatching {
                val arr = JSONArray()
                snapshot.forEach {
                    arr.put(
                        JSONObject()
                            .put("name", it.name)
                            .put("path", it.path)
                            .put("size", it.size)
                            .put("server", it.serverId)
                            .put("share", it.share)
                            .put("added", it.addedAt)
                            .put("dir", it.isDirectory),
                    )
                }
                val tmp = File(f.parentFile, "favorites.json.tmp")
                tmp.writeText(arr.toString())
                tmp.renameTo(f)
            }
        }
    }
}
