package com.toy.networkplayer.data

import android.content.Context
import androidx.compose.runtime.mutableStateMapOf
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.Executors

/** 재생 중에 화면이 안 나오거나 멈춰서 다시 불러온 영상 하나의 기록. */
data class PlaybackIssue(
    val name: String,
    /** 공유폴더 영상이면 \\PC\공유\경로, 폰 영상이면 폰 안의 경로. PC에서 원본을 찾을 때 쓴다. */
    val location: String,
    val size: Long,
    /** 다시 불러온 횟수(재생을 여러 번 했다면 모두 더한 값). */
    val count: Int,
    /** 재생을 아예 못 한 횟수. */
    val failures: Int,
    val lastAt: Long,
    /** 알아낸 영상 정보(코덱, 해상도). 모르면 빈 문자열. */
    val info: String,
    /** 마지막 진단의 판단 한 줄. */
    val verdict: String = "",
    /** 마지막 진단 전체(형식, 하드웨어 지원, 엔진 통계와 기록). */
    val diagnosis: String = "",
    /** 사용자가 재생 화면에서 직접 '문제 기록'을 남겼는지. */
    val manual: Boolean = false,
)

/**
 * "화면이 안 나와서/멈춰서 다시 불러왔어요"가 뜬 영상을 모아 둔다(files/playback_issues.json).
 * 같은 영상에서 2번 이상 생기면 '다시 인코딩할 영상' 목록에 올려서, PC에서 원본을 다시 인코딩할 수 있게
 * 목록 파일과 ffmpeg 배치 파일을 내보낸다.
 */
object PlaybackIssues {
    /** 이 횟수 이상 다시 불러오거나 한 번이라도 재생에 실패하면 다시 인코딩할 영상으로 본다. */
    const val THRESHOLD = 2

    private val items = mutableStateMapOf<String, PlaybackIssue>()
    private val writer = Executors.newSingleThreadExecutor()
    private var file: File? = null

    fun init(context: Context) {
        if (file != null) return
        val f = File(context.filesDir, "playback_issues.json")
        file = f
        runCatching {
            if (!f.exists()) return@runCatching
            val arr = JSONArray(f.readText())
            for (i in 0 until arr.length()) {
                val o = arr.getJSONObject(i)
                val it = PlaybackIssue(
                    name = o.getString("name"),
                    location = o.optString("loc"),
                    size = o.optLong("size"),
                    count = o.optInt("count"),
                    failures = o.optInt("fail"),
                    lastAt = o.optLong("at"),
                    info = o.optString("info"),
                    verdict = o.optString("verdict"),
                    diagnosis = o.optString("diag"),
                    manual = o.optBoolean("manual"),
                )
                items[key(it.name, it.size)] = it
            }
        }
    }

    private fun key(name: String, size: Long) = "${name.lowercase()}|$size"

    fun location(server: ServerConfig, entry: SmbEntry): String =
        if (server.isLocal) entry.path
        else "\\\\" + server.host + "\\" + server.share + (if (entry.path.isEmpty()) "" else "\\" + entry.path)

    /** 다시 불러왔을 때(failed=false) 또는 끝내 재생하지 못했을 때(failed=true) 부른다. */
    fun record(server: ServerConfig, entry: SmbEntry, info: String, failed: Boolean = false, report: PlaybackDiagnosis.Report? = null, counts: Boolean = true) {
        val k = key(entry.name, entry.size)
        val old = items[k]
        items[k] = PlaybackIssue(
            name = entry.name,
            location = location(server, entry),
            size = entry.size,
            // 직접 남긴 진단은 횟수에 넣지 않되, 목록에는 보이게 한다.
            count = (old?.count ?: 0) + if (failed || !counts) 0 else 1,
            failures = (old?.failures ?: 0) + if (failed) 1 else 0,
            lastAt = System.currentTimeMillis(),
            info = info.ifBlank { old?.info.orEmpty() },
            verdict = report?.verdict ?: old?.verdict.orEmpty(),
            diagnosis = report?.text ?: old?.diagnosis.orEmpty(),
            manual = (old?.manual ?: false) || !counts,
        )
        save()
    }

    /** 다시 인코딩하는 게 좋은 영상들. 문제가 많았던 것부터. */
    fun flagged(): List<PlaybackIssue> =
        items.values.filter { it.count >= THRESHOLD || it.failures > 0 || it.manual }
            .sortedWith(compareByDescending<PlaybackIssue> { it.failures }.thenByDescending { it.count }.thenByDescending { it.lastAt })

    fun remove(issue: PlaybackIssue) {
        items.remove(key(issue.name, issue.size))
        save()
    }

    fun clear() {
        items.clear()
        save()
    }

    /**
     * 목록(.txt)과 PC에서 실행할 배치 파일(.bat)을 dir에 쓴다. 쓴 파일들을 돌려준다.
     * 배치 파일은 원본 옆에 "이름_fixed.mp4"를 만든다(원본은 건드리지 않는다). PC에 ffmpeg가 있어야 한다.
     */
    fun export(dir: File): List<File> {
        val list = flagged()
        dir.mkdirs()
        val stamp = SimpleDateFormat("yyyyMMdd_HHmm", Locale.US).format(Date())
        val dateFmt = SimpleDateFormat("yyyy-MM-dd HH:mm", Locale.KOREA)

        val txt = File(dir, "다시인코딩_목록_$stamp.txt")
        txt.writeText(buildString {
            append("다시 인코딩하면 좋은 영상 ${list.size}개 (네트워크 플레이어)\r\n")
            append("재생 중 화면이 안 나오거나 멈춰서 ${THRESHOLD}번 이상 다시 불러왔거나, 재생하지 못한 영상이에요.\r\n\r\n")
            list.forEachIndexed { i, it ->
                append("${i + 1}. ${it.name}\r\n")
                append("   위치: ${it.location}\r\n")
                append("   다시 불러옴 ${it.count}번")
                if (it.failures > 0) append(" · 재생 실패 ${it.failures}번")
                append(" · 마지막 ${dateFmt.format(Date(it.lastAt))}\r\n")
                if (it.info.isNotBlank()) append("   영상 정보: ${it.info}\r\n")
                if (it.verdict.isNotBlank()) append("   판단: ${it.verdict}\r\n")
                if (it.diagnosis.isNotBlank()) {
                    append("   --- 진단 ---\r\n")
                    it.diagnosis.lines().filter { l -> l.isNotBlank() }.forEach { l -> append("   ").append(l).append("\r\n") }
                }
                append("\r\n")
            }
        })

        val bat = File(dir, "다시인코딩_$stamp.bat")
        // 윈도우 배치 파일은 한글 경로를 위해 UTF-8 코드 페이지(65001)로 돌린다.
        bat.writeText(buildString {
            append("@echo off\r\n")
            append("chcp 65001 > nul\r\n")
            append("rem 네트워크 플레이어가 만든 파일이에요. 원본은 그대로 두고 옆에 _fixed.mp4 를 만들어요.\r\n")
            append("rem ffmpeg 가 필요해요: https://ffmpeg.org 에서 받아 PATH 에 넣거나, 이 파일과 같은 폴더에 ffmpeg.exe 를 두세요.\r\n")
            append("where ffmpeg > nul 2>&1 || if not exist \"%~dp0ffmpeg.exe\" (echo ffmpeg 를 찾을 수 없어요. & pause & exit /b 1)\r\n")
            append("set FF=ffmpeg\r\n")
            append("if exist \"%~dp0ffmpeg.exe\" set FF=\"%~dp0ffmpeg.exe\"\r\n\r\n")
            list.filter { !it.location.startsWith("/") }.forEach {
                val src = it.location.replace("%", "%%")
                val dst = src.substringBeforeLast('.') + "_fixed.mp4"
                append("echo [변환] ${it.name.replace("%", "%%")}\r\n")
                append("if exist \"$dst\" (echo   이미 있어서 건너뜀) else %FF% -hide_banner -loglevel error -stats -i \"$src\" ")
                append("-map 0:v:0 -map 0:a? -c:v libx264 -preset medium -crf 20 -pix_fmt yuv420p -c:a aac -b:a 192k -movflags +faststart \"$dst\"\r\n")
            }
            append("\r\necho 끝났어요.\r\npause\r\n")
        }, Charsets.UTF_8)
        return listOf(txt, bat)
    }

    private fun save() {
        val f = file ?: return
        val snapshot = items.values.toList()
        writer.execute {
            runCatching {
                val arr = JSONArray()
                snapshot.forEach {
                    arr.put(
                        JSONObject().put("name", it.name).put("loc", it.location).put("size", it.size)
                            .put("count", it.count).put("fail", it.failures).put("at", it.lastAt).put("info", it.info)
                            .put("verdict", it.verdict).put("diag", it.diagnosis).put("manual", it.manual),
                    )
                }
                val tmp = File(f.parentFile, "playback_issues.json.tmp")
                tmp.writeText(arr.toString())
                tmp.renameTo(f)
            }
        }
    }
}
