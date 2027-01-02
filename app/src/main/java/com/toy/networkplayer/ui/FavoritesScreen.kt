package com.toy.networkplayer.ui

import androidx.compose.material3.TextButton

import kotlinx.coroutines.launch

import androidx.compose.runtime.mutableStateOf

import androidx.compose.runtime.LaunchedEffect

import androidx.compose.runtime.rememberCoroutineScope

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.lazy.grid.GridCells
import androidx.compose.foundation.lazy.grid.LazyVerticalGrid
import androidx.compose.foundation.lazy.grid.items
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TopAppBar
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import com.toy.networkplayer.data.Favorites
import com.toy.networkplayer.data.MediaKind
import com.toy.networkplayer.data.ServerConfig
import com.toy.networkplayer.data.SmbEntry

private val FILTERS = listOf("전체", "폴더", "영상", "사진")

/** 하트를 누른 폴더·사진·영상을 모아 보는 화면. 폴더는 위에, 누르면 그 폴더로 들어간다. 꾹 누르면 목록에서 뺀다. */
@OptIn(ExperimentalMaterial3Api::class)
@Composable
fun FavoritesScreen(
    servers: List<ServerConfig>,
    onBack: () -> Unit,
    onOpenImage: (server: ServerConfig, images: List<SmbEntry>, index: Int) -> Unit,
    onOpenVideo: (server: ServerConfig, videos: List<SmbEntry>, index: Int) -> Unit,
    onOpenFolder: (server: ServerConfig, folder: SmbEntry) -> Unit,
    memory: FavoritesMemory = remember { FavoritesMemory() },
) {
    val context = LocalContext.current
    val columns = remember { context.getSharedPreferences("browser", android.content.Context.MODE_PRIVATE).getInt("columns", 3) }
    var filter by remember { mutableIntStateOf(memory.filter) }
    val byId = remember(servers) { servers.associateBy { it.id } }

    // 서버가 지워진 항목은 열 수 없으니 뺀다.
    val all = Favorites.all()
        .mapNotNull { f -> byId[f.serverId]?.let { s -> s.copy(share = f.share) to f.entry } }
        // 이 기기에서 숨긴 폴더 안의 것은 즐겨찾기에서도 안 보이게.
        .filter { (s, e) -> !com.toy.networkplayer.data.HiddenFolders.isHidden(s, e) }
        .sortedBy { !it.second.isDirectory }
    val shown = all.filter { (_, e) ->
        when (filter) {
            1 -> e.kind == MediaKind.FOLDER
            2 -> e.kind == MediaKind.VIDEO
            3 -> e.kind == MediaKind.IMAGE
            else -> true
        }
    }

    // PC에서 다시 인코딩하고 이름을 바꾼 파일을 찾아 좋아요를 옮긴다(화면을 열 때 한 번, 뒤에서).
    val scope = rememberCoroutineScope()
    val movedTo = remember { mutableMapOf<String, SmbEntry>() }
    var deepSearching by remember { mutableStateOf(false) }
    var exporting by remember { mutableStateOf(false) }
    var exportResult by remember { mutableStateOf<String?>(null) }
    exportResult?.let { msg ->
        androidx.compose.material3.AlertDialog(
            onDismissRequest = { exportResult = null },
            confirmButton = { TextButton(onClick = { exportResult = null }) { Text("확인") } },
            title = { Text("좋아요 목록 내보내기") },
            text = { Text(msg) },
        )
    }
    var repairing by remember { mutableStateOf<kotlinx.coroutines.Job?>(null) }
    LaunchedEffect(Unit) {
        repairing = scope.launch {
            // PC 공유폴더의 좋아요 파일과 먼저 합친다(다른 기기나 PC 앱에서 누른 좋아요).
            val shares = (Favorites.all().mapNotNull { f -> byId[f.serverId]?.copy(share = f.share) } +
                servers.filter { it.share.isNotBlank() })
                .filter { !it.isLocal && it.share.isNotBlank() }
                .distinctBy { it.id + "|" + it.share.lowercase() }
            for (s in shares) runCatching { com.toy.networkplayer.data.SharedLikes.sync(s, force = false) }
            val current = Favorites.all()
                .mapNotNull { f -> byId[f.serverId]?.let { s -> s.copy(share = f.share) to f.entry } }
            val outcome = com.toy.networkplayer.data.FavoriteRepair.repair(current)
            val fixed = outcome.fixed
            fixed.forEach { (old, found) -> movedTo[old.path] = found }
            if (fixed.isNotEmpty()) {
                android.widget.Toast.makeText(context, "바뀐 파일 ${fixed.size}개를 찾아 좋아요를 옮겼어요", android.widget.Toast.LENGTH_SHORT).show()
            }
            // 같은 폴더에 없는 것은 공유폴더 전체에서 찾는다. 오래 걸릴 수 있어서, 여는 것은 기다리지 않는다.
            if (outcome.missing.any { it.second.kind == MediaKind.VIDEO }) {
                scope.launch {
                    deepSearching = true
                    val moved = runCatching { com.toy.networkplayer.data.FavoriteRepair.deepSearch(outcome.missing) }.getOrDefault(emptyMap())
                    moved.forEach { (old, found) -> movedTo[old.path] = found }
                    deepSearching = false
                    if (moved.isNotEmpty()) {
                        android.widget.Toast.makeText(context, "다른 폴더로 옮긴 영상 ${moved.size}개를 찾아 좋아요를 옮겼어요", android.widget.Toast.LENGTH_LONG).show()
                    }
                }
            }
        }
    }

    fun openNow(server: ServerConfig, e: SmbEntry, list: List<Pair<ServerConfig, SmbEntry>>) {
        // 같은 공유폴더에 있는 즐겨찾기끼리 이어서 넘겨 볼 수 있게 묶는다.
        val same = list.filter { (s, x) -> s.id == server.id && s.share == server.share && x.kind == e.kind }.map { it.second }
            .ifEmpty { listOf(e) }
        when (e.kind) {
            MediaKind.VIDEO -> onOpenVideo(server, same, same.indexOf(e).coerceAtLeast(0))
            MediaKind.IMAGE -> onOpenImage(server, same, same.indexOf(e).coerceAtLeast(0))
            MediaKind.FOLDER -> onOpenFolder(server, e)
            else -> Unit
        }
    }

    fun open(server: ServerConfig, e0: SmbEntry) {
        scope.launch {
            // 고치는 중이면 끝날 때까지 기다렸다가, 고쳐진 목록으로 연다.
            if (e0.kind == MediaKind.VIDEO || e0.kind == MediaKind.IMAGE) repairing?.join()
            val fresh = Favorites.all()
                .mapNotNull { f -> byId[f.serverId]?.let { s -> s.copy(share = f.share) to f.entry } }
                .filter { (s, x) -> !com.toy.networkplayer.data.HiddenFolders.isHidden(s, x) }
            val target = movedTo[e0.path] ?: e0
            val e = fresh.firstOrNull { (s, x) -> s.id == server.id && s.share == server.share && x.path == target.path }?.second
                ?: fresh.firstOrNull { (s, x) -> s.id == server.id && s.share == server.share && x.path == e0.path }?.second
                ?: fresh.firstOrNull { (s, x) -> s.id == server.id && x.name.equals(e0.name, true) }?.second
                ?: e0
            openNow(server, e, fresh)
        }
    }

    Scaffold(
        topBar = {
            TopAppBar(
                title = { Text("즐겨찾기") },
                navigationIcon = { IconButton(onClick = onBack) { Icon(Icons.AutoMirrored.Filled.ArrowBack, "뒤로") } },
                actions = {
                    TextButton(
                        enabled = !exporting,
                        onClick = {
                            exporting = true
                            scope.launch {
                                val r = runCatching { com.toy.networkplayer.data.LikesExport.export(context, servers) }.getOrNull()
                                exporting = false
                                exportResult = when {
                                    r == null -> "내보내지 못했어요. 잠시 뒤 다시 해 주세요."
                                    r.count == 0 -> "PC에 있는 좋아요가 없어요."
                                    else -> buildString {
                                        append("좋아요 ${r.count}개를 내보냈어요.\n\n")
                                        if (r.toShares.isNotEmpty()) append("PC 공유폴더 맨 위에 '${com.toy.networkplayer.data.LikesExport.FILE_NAME}'로 저장했어요:\n" + r.toShares.joinToString("\n") + "\n\n")
                                        if (r.failedShares.isNotEmpty()) append("쓰지 못한 공유폴더(쓰기 권한 확인):\n" + r.failedShares.joinToString("\n") + "\n\n")
                                        r.phoneFile?.let { append("폰에도 저장했어요: ${it.absolutePath}\n\n") }
                                        append("PC 앱의 '좋아요 목록 가져오기'에서 이 파일을 고르면 PC에도 좋아요가 생겨요.")
                                    }
                                }
                            }
                        },
                    ) { Text(if (exporting) "내보내는 중..." else "목록 내보내기") }
                },
            )
        },
    ) { padding ->
        Column(Modifier.fillMaxSize().padding(padding)) {
            Row(Modifier.padding(horizontal = 12.dp), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                FILTERS.forEachIndexed { i, label ->
                    FilterChip(selected = filter == i, onClick = { filter = i; memory.filter = i }, label = { Text(label) })
                }
            }
            if (deepSearching) {
                Text(
                    "옮겨진 영상을 공유폴더 전체에서 찾는 중...",
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(horizontal = 16.dp, vertical = 4.dp),
                )
                androidx.compose.material3.LinearProgressIndicator(Modifier.fillMaxWidth().padding(horizontal = 16.dp))
            }
            if (shown.isEmpty()) {
                Box(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
                    Text("폴더나 파일을 꾹 눌러 좋아요를 고르거나\n재생 화면의 ♥를 눌러 추가하세요", textAlign = androidx.compose.ui.text.style.TextAlign.Center, style = MaterialTheme.typography.bodyMedium)
                }
            } else {
                LazyVerticalGrid(
                    columns = GridCells.Fixed(if (columns == 0) 3 else columns),
                    modifier = Modifier.fillMaxSize(),
                    state = rememberGridState(memory.scroll),
                    contentPadding = PaddingValues(10.dp),
                    horizontalArrangement = Arrangement.spacedBy(10.dp),
                    verticalArrangement = Arrangement.spacedBy(14.dp),
                ) {
                    items(shown, key = { (s, e) -> if (e.isDirectory) "dir|${s.id}|${s.share}|${e.path}" else e.name }) { (server, e) ->
                        Tile(
                            server,
                            e,
                            compact = columns >= 4,
                            onClick = { open(server, e) },
                            onLongClick = { toggleFavorite(context, server, e) },
                        )
                    }
                }
            }
        }
    }
}

/** 재생 화면에 갔다 와도 필터와 스크롤 위치를 그대로 두기 위한 보관함. */
class FavoritesMemory {
    var filter = 0
    val scroll = ScrollMemory()
}
