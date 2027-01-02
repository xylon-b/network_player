package com.toy.networkplayer.data

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors

/**
 * 영상별 시청 기록과 길이. 앱 내부 파일(history.json)에 저장한다.
 * 기록과 길이(durations.json) 모두 파일 이름 기준이라, 파일을 다른 폴더·하드·서버로 옮겨도 이름이 같으면 그대로 따라온다.
 */
data class WatchRecord(
    val playCount: Int = 0,
    val lastPlayed: Long = 0L,
    val durationMs: Long = 0L,
    val positionMs: Long = 0L,
)

object WatchHistory {
    private val records = ConcurrentHashMap<String, WatchRecord>()
    private val writer = Executors.newSingleThreadExecutor()
    private var file: File? = null
    private val durations = ConcurrentHashMap<String, Long>()
    private var durationFile: File? = null

    fun init(context: Context) {
        if (file != null) return
        val f = File(context.filesDir, "history.json")
        file = f
        var migrated = false
        runCatching {
            if (f.exists()) {
                val root = JSONObject(f.readText())
                root.keys().forEach { k ->
                    val o = root.getJSONObject(k)
                    val r = WatchRecord(
                        playCount = o.optInt("c"),
                        lastPlayed = o.optLong("l"),
                        durationMs = o.optLong("d"),
                        positionMs = o.optLong("p"),
                    )
                    // 예전 기록은 "주소|공유|경로"로 저장돼 있었다. 이름만 남기고, 같은 이름끼리는 합친다.
                    val nk = if ('|' in k) nameKey(k.substringAfter('|').substringAfter('|')) else k
                    if (nk != k) migrated = true
                    records[nk] = records[nk]?.let { merge(it, r) } ?: r
                }
            }
        }
        if (migrated) save()
        val df = File(context.filesDir, "durations.json")
        durationFile = df
        runCatching {
            if (df.exists()) {
                val root = JSONObject(df.readText())
                root.keys().forEach { k -> durations[k] = root.getLong(k) }
            }
        }
    }

    private fun nameKey(path: String) = path.substringAfterLast('\\').substringAfterLast('/').lowercase()

    /** 같은 영상의 기록 두 개를 하나로: 횟수는 더하고, 최근 기록의 시각과 위치를 쓴다. */
    private fun merge(a: WatchRecord, b: WatchRecord): WatchRecord {
        val newer = if (b.lastPlayed > a.lastPlayed) b else a
        return newer.copy(playCount = a.playCount + b.playCount, durationMs = maxOf(a.durationMs, b.durationMs))
    }

    @Suppress("UNUSED_PARAMETER")
    private fun key(server: ServerConfig, path: String) = nameKey(path)

    fun get(server: ServerConfig, entry: SmbEntry): WatchRecord {
        val r = records[key(server, entry.path)] ?: WatchRecord()
        val d = lookupDuration(entry) ?: return r
        return if (d > 0) r.copy(durationMs = d) else r
    }

    /**
     * 영상 길이는 "이름|용량"으로 저장한다. 이름만 같은 다른 영상이 남의 길이를 가져가지 않게.
     * 용량을 모르면(0) 예전처럼 이름만 쓴다.
     */
    private fun durationKey(name: String, size: Long) = if (size > 0) "${name.lowercase()}|$size" else name.lowercase()

    private fun durationKey(entry: SmbEntry) = durationKey(entry.name, entry.size)

    /** 저장된 길이. 예전 방식(이름만)으로 저장된 값이 있으면 처음 찾는 영상의 것으로 옮겨 준다. */
    private fun lookupDuration(entry: SmbEntry): Long? {
        val k = durationKey(entry)
        durations[k]?.let { return it }
        if (entry.size <= 0) return null
        val legacy = durations.remove(entry.name.lowercase()) ?: return null
        durations[k] = legacy
        saveDurations()
        return legacy
    }

    /** 알고 있는 영상 길이(ms). 모르면 0. */
    fun duration(entry: SmbEntry): Long = lookupDuration(entry)?.coerceAtLeast(0L) ?: 0L

    /** 길이를 이미 확인했는지(읽기 실패도 확인한 것으로 친다). */
    fun hasDuration(entry: SmbEntry): Boolean = lookupDuration(entry) != null

    fun markPlayed(server: ServerConfig, path: String) = update(key(server, path)) {
        it.copy(playCount = it.playCount + 1, lastPlayed = System.currentTimeMillis())
    }

    /** ms가 0 이하면 "읽을 수 없는 영상"으로 기록해서 다음에 다시 시도하지 않는다. */
    fun setDuration(entry: SmbEntry, ms: Long) {
        val k = durationKey(entry)
        val value = if (ms > 0) ms else -1L
        val old = durations[k]
        if (old == value || (value < 0 && old != null)) return
        durations[k] = value
        saveDurations()
    }

    fun setPosition(server: ServerConfig, path: String, ms: Long) = update(key(server, path)) { it.copy(positionMs = ms) }

    /** 이름이 바뀐 파일의 기록을 새 이름으로 옮긴다. 폴더는 안에 든 파일 이름이 그대로라 할 일이 없다. */
    fun renamed(server: ServerConfig, old: SmbEntry, newPath: String) {
        if (old.isDirectory) return
        val oldKey = key(server, old.path)
        val newKey = key(server, newPath)
        if (oldKey == newKey) return
        records.remove(oldKey)?.let { r ->
            records[newKey] = records[newKey]?.let { merge(it, r) } ?: r
            save()
        }
        val newName = newPath.substringAfterLast('\\').substringAfterLast('/')
        durations.remove(durationKey(old))?.let {
            durations[durationKey(newName, old.size)] = it
            saveDurations()
        }
    }

    /** 지운 파일의 기록을 뺀다. 폴더는 안에 든 파일을 알 수 없으니 기록을 남겨 둔다(같은 이름이 다른 곳에 있을 수도 있다). */
    fun deleted(server: ServerConfig, entry: SmbEntry) {
        if (entry.isDirectory) return
        val k = key(server, entry.path)
        if (records.remove(k) != null) save()
        if (durations.remove(durationKey(entry)) != null) saveDurations()
    }

    private fun update(k: String, change: (WatchRecord) -> WatchRecord) {
        records[k] = change(records[k] ?: WatchRecord())
        save()
    }

    private fun saveDurations() {
        val f = durationFile ?: return
        val snapshot = HashMap(durations)
        writer.execute {
            runCatching {
                val root = JSONObject()
                snapshot.forEach { (k, v) -> root.put(k, v) }
                val tmp = File(f.parentFile, "durations.json.tmp")
                tmp.writeText(root.toString())
                tmp.renameTo(f)
            }
        }
    }

    private fun save() {
        val f = file ?: return
        val snapshot = HashMap(records)
        writer.execute {
            runCatching {
                val root = JSONObject()
                snapshot.forEach { (k, r) ->
                    root.put(k, JSONObject().put("c", r.playCount).put("l", r.lastPlayed).put("d", r.durationMs).put("p", r.positionMs))
                }
                val tmp = File(f.parentFile, "history.json.tmp")
                tmp.writeText(root.toString())
                tmp.renameTo(f)
            }
        }
    }
}
