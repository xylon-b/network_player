package com.toy.networkplayer.ui

import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import com.toy.networkplayer.data.MediaKind
import com.toy.networkplayer.data.ServerConfig
import com.toy.networkplayer.data.SmbEntry
import com.toy.networkplayer.data.Thumbnails
import com.toy.networkplayer.data.WatchHistory
import kotlinx.coroutines.coroutineScope
import kotlinx.coroutines.launch

/** 영상 길이순 정렬을 위해 아직 길이를 모르는 영상을 읽는 중인 상태. tick이 오르면 다시 정렬한다. */
class DurationProbe {
    var tick by mutableIntStateOf(0)
    var progress by mutableStateOf<String?>(null)
}

/**
 * 길이순 정렬일 때, 폴더 안에서 길이를 모르는 영상만 골라 읽어 둔다(한 번 읽은 길이는 저장돼서 다음엔 바로 정렬).
 * 다 읽기 전에도 아는 영상부터 정렬해서 보여주고, 모르는 영상은 맨 뒤에 둔다.
 */
@Composable
fun rememberDurationProbe(server: ServerConfig, entries: List<SmbEntry>?, active: Boolean): DurationProbe {
    val probe = remember { DurationProbe() }
    LaunchedEffect(server, entries, active) {
        probe.progress = null
        if (!active || entries == null) return@LaunchedEffect
        val unknown = entries.filter { it.kind == MediaKind.VIDEO && !WatchHistory.hasDuration(it) }
        if (unknown.isEmpty()) return@LaunchedEffect
        var done = 0
        probe.progress = "영상 길이 확인 중 0/${unknown.size}"
        try {
            coroutineScope {
                unknown.forEach { v ->
                    launch {
                        Thumbnails.probeDuration(server, v)
                        done++
                        probe.progress = "영상 길이 확인 중 $done/${unknown.size}"
                        // 목록이 너무 자주 들썩이지 않게 띄엄띄엄 다시 정렬한다.
                        if (done % 25 == 0) probe.tick++
                    }
                }
            }
        } finally {
            probe.progress = null
            probe.tick++
        }
    }
    return probe
}

@Composable
fun ProgressLine(msg: String) {
    Row(Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
        Text(msg, style = MaterialTheme.typography.bodySmall, modifier = Modifier.padding(start = 10.dp))
    }
}
