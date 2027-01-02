package com.toy.networkplayer.data

import android.content.Context
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

/**
 * 좋아요 목록을 글자 파일로 내보낸다. PC 앱의 '좋아요 목록 가져오기'가 읽는다.
 * 공유폴더마다 맨 위에 `좋아요목록.txt`를 쓰고, 폰의 받은 파일 폴더에도 전체를 한 파일로 남긴다.
 *
 * 형식 (UTF-8, 탭으로 구분, #으로 시작하면 설명 줄):
 * ```
 * # networkplayer-likes-list 1
 * # 공유폴더: \\192.168.0.10\영상
 * 공유폴더\tfolder\영상.mp4\t영상.mp4\t길이(초, 모르면 0)\t크기(바이트, 모르면 0)
 * ```
 * 폴더 좋아요는 파일 이름 칸이 비어 있고 경로 끝에 `\`가 붙는다.
 */
object LikesExport {
    const val FILE_NAME = "좋아요목록.txt"
    private const val HEADER = "# networkplayer-likes-list 1"

    class Outcome(val toShares: List<String>, val failedShares: List<String>, val phoneFile: File?, val count: Int)

    private fun unc(server: ServerConfig) = "\\\\" + server.host + "\\" + server.share

    private fun line(server: ServerConfig, f: Favorite): String {
        val path = f.path.replace('/', '\\').trim('\\')
        val secs = if (f.isDirectory) 0 else WatchHistory.duration(f.entry) / 1000
        return listOf(unc(server), if (f.isDirectory) "$path\\" else path, if (f.isDirectory) "" else f.name, secs.toString(), f.size.coerceAtLeast(0).toString())
            .joinToString("\t")
    }

    suspend fun export(context: Context, servers: List<ServerConfig>): Outcome = withContext(Dispatchers.IO) {
        val byId = servers.associateBy { it.id }
        val groups = Favorites.all()
            .filter { it.serverId != ServerConfig.LOCAL_ID }
            .mapNotNull { f -> byId[f.serverId]?.let { it.copy(share = f.share) to f } }
            .groupBy { (s, _) -> s.id + "|" + s.share.lowercase() }
        val stamp = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.KOREA).format(Date())
        val ok = mutableListOf<String>()
        val failed = mutableListOf<String>()
        val all = StringBuilder(HEADER).append('\n').append("# 내보낸 시각: ").append(stamp).append('\n')
        var count = 0
        for ((_, items) in groups) {
            val server = items.first().first
            val lines = items.sortedBy { it.second.path.lowercase() }.map { line(server, it.second) }
            count += lines.size
            val text = buildString {
                append(HEADER).append('\n')
                append("# 공유폴더: ").append(unc(server)).append('\n')
                append("# 내보낸 시각: ").append(stamp).append('\n')
                append("# 공유폴더\t경로\t파일 이름\t길이(초)\t크기(바이트)\n")
                lines.forEach { append(it).append('\n') }
            }
            all.append("# 공유폴더: ").append(unc(server)).append('\n')
            lines.forEach { all.append(it).append('\n') }
            runCatching { SmbRepository.writeSmallFile(server, FILE_NAME, text.toByteArray(Charsets.UTF_8)) }
                .onSuccess { ok += unc(server) }
                .onFailure { failed += unc(server) }
        }
        val phone = runCatching {
            val dir = AppSettings.downloadDir(context).apply { mkdirs() }
            File(dir, FILE_NAME).apply { writeText(all.toString(), Charsets.UTF_8) }
        }.getOrNull()
        Outcome(ok, failed, phone, count)
    }
}
