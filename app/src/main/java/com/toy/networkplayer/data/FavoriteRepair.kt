package com.toy.networkplayer.data

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext

/**
 * PC에서 다시 인코딩한 파일을 좋아요가 따라가게 한다.
 * 흔한 흐름: LessCut이 `영상_변환.mp4`를 만들고, 원본(`영상.mkv`)을 지운 뒤 새 파일 이름을 `영상.mp4`로 바꾼다.
 * 그러면 좋아요에 저장된 경로가 없어지므로, 같은 폴더에서 이름(확장자 뺀 부분)이 같은 파일을 찾아 옮긴다.
 * `_변환`, ` (2)`가 붙은 채로 둔 파일도 찾는다. 재생 기록과 화면 설정도 같이 옮긴다.
 */
object FavoriteRepair {
    private val SUFFIXES = listOf("_변환", "_fixed")

    /** 확장자, 끝의 " (2)", "_변환" 같은 꼬리를 뗀 이름. */
    fun baseName(name: String): String {
        var s = name.substringBeforeLast('.', name).trim().lowercase()
        repeat(2) {
            s = s.replace(Regex("""\s*\(\d+\)$"""), "")
            SUFFIXES.forEach { if (s.endsWith(it)) s = s.removeSuffix(it) }
        }
        return s.trim()
    }

    /** 같은 폴더에서 [old]를 대신할 파일을 고른다. 이름(확장자 제외)이 완전히 같은 것을 먼저, 없으면 꼬리만 다른 것. */
    fun pick(old: SmbEntry, siblings: List<SmbEntry>): SmbEntry? {
        val files = siblings.filter { !it.isDirectory && it.kind == old.kind }
        if (files.any { it.name.equals(old.name, ignoreCase = true) }) return null
        val stem = old.name.substringBeforeLast('.', old.name).lowercase()
        files.firstOrNull { it.name.substringBeforeLast('.', it.name).lowercase() == stem }?.let { return it }
        val base = baseName(old.name)
        return files.filter { baseName(it.name) == base }.maxByOrNull { it.modified }
    }

    private suspend fun listFolder(server: ServerConfig, folder: String): List<SmbEntry>? = runCatching {
        if (server.isLocal) LocalFiles.list(folder, showHidden = true) else SmbRepository.list(server, folder)
    }.getOrNull()

    private fun parentOf(server: ServerConfig, path: String): String =
        path.substringBeforeLast(server.separator, "")

    /**
     * [items]의 파일 좋아요 중 사라진 것을 찾아 고친다. 폴더마다 한 번만 읽는다.
     * 바뀐 항목을 (옛 것 → 새 것)으로 돌려준다.
     */
    suspend fun repair(items: List<Pair<ServerConfig, SmbEntry>>): Map<SmbEntry, SmbEntry> = withContext(Dispatchers.IO) {
        val result = mutableMapOf<SmbEntry, SmbEntry>()
        items.filter { !it.second.isDirectory }
            .groupBy { (s, e) -> Triple(s.id, s.share, parentOf(s, e.path).lowercase()) }
            .forEach { (_, group) ->
                val server = group.first().first
                val siblings = listFolder(server, parentOf(server, group.first().second.path)) ?: return@forEach
                for ((_, old) in group) {
                    // 이름은 그대로인데 크기가 다르면(다시 인코딩했거나 PC에서 받은 좋아요) 크기만 고친다. 썸네일이 크기로 찾기 때문.
                    val same = siblings.firstOrNull { !it.isDirectory && it.name.equals(old.name, true) }
                    if (same != null) {
                        if (same.size != old.size) withContext(Dispatchers.Main) { Favorites.relinked(server, old, same) }
                        continue
                    }
                    val found = pick(old, siblings) ?: continue
                    relink(server, old, found)
                    result[old] = found
                }
            }
        result
    }

    private suspend fun relink(server: ServerConfig, old: SmbEntry, found: SmbEntry) = withContext(Dispatchers.Main) {
        Favorites.relinked(server, old, found)
        WatchHistory.renamed(server, old, found.path)
        VideoSettings.renamed(old, found.name)
    }
}
