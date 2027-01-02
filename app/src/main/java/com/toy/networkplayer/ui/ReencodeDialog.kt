package com.toy.networkplayer.ui

import androidx.compose.runtime.remember

import androidx.compose.runtime.mutableStateOf

import androidx.compose.runtime.setValue

import androidx.compose.runtime.getValue

import android.widget.Toast
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import com.toy.networkplayer.data.AppSettings
import com.toy.networkplayer.data.LocalFiles
import com.toy.networkplayer.data.PlaybackIssues
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

/** 재생 중 화면 문제가 반복된 영상 목록. 목록과 PC용 배치 파일을 저장 위치에 내보낼 수 있다. */
@Composable
fun ReencodeDialog(onDismiss: () -> Unit) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val list = PlaybackIssues.flagged()
    var detail by remember { mutableStateOf<com.toy.networkplayer.data.PlaybackIssue?>(null) }
    detail?.let { d ->
        AlertDialog(
            onDismissRequest = { detail = null },
            title = { Text("진단: ${d.name}", maxLines = 2, overflow = TextOverflow.Ellipsis) },
            text = {
                Column(Modifier.heightIn(max = 480.dp).verticalScroll(rememberScrollState())) {
                    androidx.compose.foundation.text.selection.SelectionContainer {
                        Text(d.diagnosis.ifBlank { "진단 기록이 없어요(이전 버전에서 생긴 기록)." }, style = MaterialTheme.typography.bodySmall)
                    }
                }
            },
            confirmButton = { TextButton(onClick = { detail = null }) { Text("닫기") } },
        )
    }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text("다시 인코딩할 영상 ${list.size}개") },
        text = {
            Column(Modifier.heightIn(max = 440.dp).verticalScroll(rememberScrollState())) {
                Text(
                    "재생 중 화면이 안 나오거나 멈춰서 ${PlaybackIssues.THRESHOLD}번 이상 다시 불러왔거나, 재생하지 못했거나, 재생 화면의 벌레 버튼으로 직접 기록한 영상이에요. " +
                        "'PC용 파일 저장'을 누르면 저장 위치에 목록(.txt)과 변환 배치 파일(.bat)을 만들어요. " +
                        "배치 파일을 PC로 옮겨 실행하면 원본 옆에 _fixed.mp4 를 만들어요(ffmpeg 필요, 원본은 그대로).",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                if (list.isEmpty()) {
                    Text("아직 없어요", Modifier.padding(top = 16.dp))
                }
                list.forEach { issue ->
                    HorizontalDivider(Modifier.padding(vertical = 6.dp))
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(issue.name, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodyMedium)
                            Text(
                                buildString {
                                    if (issue.manual && issue.count == 0 && issue.failures == 0) append("직접 기록") else append("다시 불러옴 ${issue.count}번")
                                    if (issue.failures > 0) append(" · 재생 실패 ${issue.failures}번")
                                    if (issue.info.isNotBlank()) append(" · ${issue.info}")
                                },
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            if (issue.verdict.isNotBlank()) {
                                Text(issue.verdict, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.primary)
                            }
                            Text(issue.location, maxLines = 2, overflow = TextOverflow.Ellipsis, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                            if (issue.diagnosis.isNotBlank()) {
                                TextButton(onClick = { detail = issue }, contentPadding = androidx.compose.foundation.layout.PaddingValues(0.dp)) { Text("진단 자세히") }
                            }
                        }
                        IconButton(onClick = { PlaybackIssues.remove(issue) }) { Icon(Icons.Default.Close, "목록에서 빼기") }
                    }
                }
            }
        },
        confirmButton = {
            TextButton(
                enabled = list.isNotEmpty(),
                onClick = {
                    scope.launch {
                        val dir = AppSettings.downloadDir(context)
                        runCatching { withContext(Dispatchers.IO) { PlaybackIssues.export(dir) } }
                            .onSuccess { files ->
                                LocalFiles.scan(*files.toTypedArray())
                                Toast.makeText(context, "저장했어요: ${LocalFiles.pretty(dir.absolutePath)}", Toast.LENGTH_LONG).show()
                            }
                            .onFailure {
                                Toast.makeText(context, "저장하지 못했어요. 설정에서 휴대폰 파일 접근을 허용해 주세요", Toast.LENGTH_LONG).show()
                            }
                    }
                },
            ) { Text("PC용 파일 저장") }
        },
        dismissButton = {
            Row {
                if (list.isNotEmpty()) TextButton(onClick = { PlaybackIssues.clear() }) { Text("모두 지우기") }
                TextButton(onClick = onDismiss) { Text("닫기") }
            }
        },
    )
}
