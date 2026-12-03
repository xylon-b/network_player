package com.toy.networkplayer.ui

import android.content.SharedPreferences
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.UnfoldMore
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.toy.networkplayer.data.MediaKind
import com.toy.networkplayer.data.SmbEntry

/**
 * 펼쳐 보기: 고른 폴더와 그 아래 모든 폴더의 영상만 한 목록으로 모아 보여준다.
 * 실제 폴더 구조는 건드리지 않고 화면에서만 펼친다. 폴더마다 켜 둔 상태를 기억한다.
 */
object FlatView {
    private const val KEY = "flat_paths"

    fun isOn(prefs: SharedPreferences, key: String): Boolean =
        key.lowercase() in (prefs.getStringSet(KEY, emptySet()) ?: emptySet())

    fun set(prefs: SharedPreferences, key: String, on: Boolean) {
        val set = (prefs.getStringSet(KEY, emptySet()) ?: emptySet()).toMutableSet()
        if (on) set += key.lowercase() else set -= key.lowercase()
        prefs.edit().putStringSet(KEY, set).apply()
    }

    class Result(val videos: List<SmbEntry>, val subtitles: List<SmbEntry>, val folders: Int, val rootError: Throwable?)

    /**
     * root부터 아래 폴더를 차례로 훑어 영상과 자막을 모은다. 읽을 수 없는 하위 폴더는 건너뛴다.
     * 훑는 동안 onUpdate로 지금까지 찾은 것을 알려준다.
     */
    suspend fun scan(
        root: String,
        list: suspend (String) -> List<SmbEntry>,
        onUpdate: (Result, done: Boolean) -> Unit,
    ): Result {
        val videos = ArrayList<SmbEntry>()
        val subs = ArrayList<SmbEntry>()
        val queue = ArrayDeque(listOf(root))
        var folders = 0
        var rootError: Throwable? = null
        var lastShown = 0L
        while (queue.isNotEmpty()) {
            val dir = queue.removeFirst()
            val entries = runCatching { list(dir) }
                .onFailure { if (dir == root) rootError = it }
                .getOrNull() ?: continue
            folders++
            for (e in entries) {
                when {
                    e.isDirectory -> queue.add(e.path)
                    e.isSubtitle -> subs.add(e)
                    e.kind == MediaKind.VIDEO -> videos.add(e)
                }
            }
            val now = System.currentTimeMillis()
            if (now - lastShown > 700) {
                lastShown = now
                onUpdate(Result(videos.toList(), subs.toList(), folders, null), false)
            }
        }
        return Result(videos.toList(), subs.toList(), folders, rootError).also { onUpdate(it, true) }
    }

    /** 펼친 목록에서 영상이 들어 있는 폴더를 root 기준으로 보여줄 때 쓴다. 바로 아래면 빈 문자열. */
    fun relativeFolder(root: String, entry: SmbEntry, separator: Char): String {
        val parent = entry.path.substringBeforeLast(separator, "")
        if (parent.length <= root.length) return ""
        return parent.substring(root.length).trimStart(separator).replace(separator, '/')
    }
}

/** 펼쳐 보는 중임을 알려주는 띠. 끄기를 누르면 원래 폴더 보기로 돌아간다. */
@Composable
fun FlatBar(count: Int, scanning: String?, onOff: () -> Unit) {
    Row(
        Modifier
            .fillMaxWidth()
            .background(MaterialTheme.colorScheme.secondaryContainer)
            .padding(start = 16.dp, end = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Icon(Icons.Default.UnfoldMore, null, modifier = Modifier.size(18.dp))
        Text(
            scanning ?: "하위 폴더까지 펼침 · 영상 ${count}개",
            style = MaterialTheme.typography.bodyMedium,
            modifier = Modifier.padding(start = 8.dp).weight(1f),
        )
        TextButton(onClick = onOff) { Text("끄기") }
    }
}
